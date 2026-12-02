"""Proof that a fix works: red on the old code, green on the new, and no new errors in live traffic."""
import time
from datetime import datetime, timezone

from . import triage
from .tools import INCIDENT_TEST, run_pytest, run_test_at_commit


def red_green(run, broken_sha, prod_sigs, good_sha=None):
    """The repro test must pass on the last good release, fail on the broken one, and pass on the fix."""
    test = run.repo / INCIDENT_TEST
    red_passed, red_out = run_test_at_commit(run, broken_sha, test, "redcheck")
    good_passed, good_out = run_test_at_commit(run, good_sha, test, "goodcheck") if good_sha else (None, "")
    green_passed, green_out = run_pytest(run.repo, INCIDENT_TEST, timeout=45)
    exc_types = {s.split(" @ ")[0] for s in prod_sigs}
    same_error = next((e for e in exc_types if e in red_out), None)
    return {"good": good_passed, "red": not red_passed, "green": green_passed,
            "matches_production_error": same_error,
            "good_output": good_out, "red_output": red_out, "green_output": green_out}


def deploy_fix(run, summary, attempt):
    version = f"1.4.{1 + attempt}"
    branch = f"incident/{run.sid.lower()}-{attempt}"
    run.git_out("checkout", "-q", "-b", branch, check=True)
    (run.repo / "VERSION").write_text(version + "\n", encoding="utf-8", newline="\n")
    first = summary.strip().splitlines()[0] if summary.strip() else "incident fix"
    sha = run._commit(f"fix: {first[:72]}\n\n{summary}\n\nAutomated fix by NightShift", "NightShift",
                      datetime.now(timezone.utc))
    run.git_out("checkout", "-q", "main", check=True)
    run.git_out("merge", "-q", "--ff-only", branch, check=True)
    run.git_out("tag", f"v{version}")
    run.monitor.reset_incident()
    run.monitor.quiet(10)
    run._event("deploy", version=version, sha=sha, by="nightshift")
    up = run.restart_app()
    t_up = time.time()
    run.monitor.reset_incident(since=t_up)  # judge the new version only on its own traffic
    return {"sha": sha, "version": version, "branch": branch, "up": up, "t_up": t_up}


def rollback(run, to_sha, version, settle=20):
    """The agent gave up after deploying fixes that failed live: undo them so production is no worse than
    when we were paged, then hand over to a human. Code only; a migration that already ran stays applied."""
    run.git_out("reset", "-q", "--hard")  # drop the agent's uncommitted edits (a crash restart would load them)
    run.git_out("checkout", "-q", "main", check=True)
    fixes = run.git_out("rev-list", "--reverse", f"{to_sha}..HEAD").split()
    before = run.loadgen.stats.summary(20)
    run.git_out("revert", "--no-edit", "--no-commit", f"{to_sha}..HEAD", check=True)
    sha = run._commit(f"rollback: undo {len(fixes)} failed NightShift fix(es), back to {to_sha}\n\n"
                      "Automated rollback by NightShift; incident escalated to a human.", "NightShift",
                      datetime.now(timezone.utc))
    run.git_out("tag", f"v{version}")
    run.monitor.reset_incident()
    run.monitor.quiet(10)
    run._event("deploy", version=version, sha=sha, by="nightshift-rollback")
    up = run.restart_app()
    t_up = time.time()
    time.sleep(settle)
    after = run.loadgen.stats.summary(20, since=t_up)
    return {"sha": sha, "version": version, "to": to_sha, "reverted": fixes, "up": up, "t_up": t_up,
            "error_rate_before": before["error_rate"], "error_rate_after": after["error_rate"],
            "p95_after": after["p95_ms"]}


def host_wide_slowdown(run, client):
    """True when nearly every route (health check included) is slow at once: the machine, not the code."""
    base = run.monitor.baseline["route_p95_ms"]
    routes = [(r, v) for r, v in client["routes"].items() if v["count"] >= 8 and r in base]
    if len(routes) < 4:
        return False
    slow = [r for r, v in routes if v["p95_ms"] > 3 * base[r]]
    return len(slow) >= 0.8 * len(routes) and "GET /health" in slow


def live_check(run, t_up, before_sigs, incident_sigs, watch=45, max_rewatch=2):
    """Watch real traffic after the fix deploy.

    Errors are judged over the whole period. If the only problem is latency and it hits every route at
    once (host overloaded / laptop asleep), that window is inconclusive: watch a fresh window instead of
    blaming the fix.
    """
    time.sleep(watch)
    rewatched = 0
    judge_from = t_up
    while True:
        alerts = [a for a in run.monitor.alerts if a["ts"] > judge_from]
        client = run.loadgen.stats.summary(20, since=judge_from)
        latency_only = alerts and all(a["name"] == "HighLatency" for a in alerts) and client["error_rate"] < 0.02
        if latency_only and rewatched < max_rewatch and host_wide_slowdown(run, client):
            rewatched += 1
            judge_from = time.time()
            run.monitor.reset_incident(since=judge_from)
            time.sleep(watch)
            continue
        break
    result = _judge(run, t_up, before_sigs, incident_sigs, alerts, watch)
    result["rewatched_for_host_slowdown"] = rewatched
    return result


def _judge(run, t_up, before_sigs, incident_sigs, alerts, watch):
    records = triage.read_jsonl(run.logs / "app.log")
    after = triage.error_signatures(records, since=t_up + 1)
    still = {s: d for s, d in after.items() if s in incident_sigs}
    new = {s: d for s, d in after.items() if s not in incident_sigs and s not in before_sigs}
    events = [e for e in triage.read_jsonl(run.logs / "events.jsonl")
              if e["event"] in ("crash", "oom_killed") and triage.ts(e["ts"]) > t_up]
    client = run.loadgen.stats.summary(20)
    ok = not alerts and not still and not new and not events and client["error_rate"] < 0.02
    return {"ok": ok, "alerts": alerts, "still_failing": still, "new_errors": new, "crashes": events,
            "client": client, "watched_s": watch}


def feedback(live):
    lines = ["The fix was deployed but live verification FAILED:"]
    for a in live["alerts"]:
        lines.append(f"- alert {a['name']}: {a['summary']}")
    for s, d in live["still_failing"].items():
        lines.append(f"- the original error is still happening: {s} x{d['count']}")
    for s, d in live["new_errors"].items():
        tb = "\n".join(d["traceback"].strip().splitlines()[-6:])
        lines.append(f"- NEW error introduced after the fix (regression): {s} x{d['count']}\n{tb}")
    for e in live["crashes"]:
        lines.append(f"- process event: {e['event']}")
    c = live["client"]
    lines.append(f"- traffic now: {c['error_rate']:.1%} errors, p95 {c['p95_ms']}ms")
    lines.append("Production is running your fix right now. Investigate why it didn't work and fix it. "
                 "Phase: FIX.")
    return "\n".join(lines)
