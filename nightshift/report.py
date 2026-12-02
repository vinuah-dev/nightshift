"""Incident report in Markdown."""
from datetime import datetime, timezone


def _t(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%H:%M:%S UTC") if ts else "-"


def _block(text, lang=""):
    return f"```{lang}\n{(text or '').strip()}\n```"


def render(r, run):
    d = r.get("diagnosis") or {}
    times = r.get("times", {})
    out = [f"# Incident report: {r['scenario']}",
           "",
           f"**Status:** {r['status']}"
           + (f" · **time to resolve:** {r['mttr_s']}s from page" if "mttr_s" in r else "")
           + f" · **agent:** {r.get('llm', '-')}",
           ""]
    if r["status"] == "not_detected":
        return "\n".join(out + ["The monitor did not alert."])

    out += ["## Timeline", "",
            "| Time | Event |", "|---|---|",
            f"| {_t(times.get('fault_deployed'))} | Release 1.4.1 deployed |",
            f"| {_t(times.get('alert'))} | Paged |",
            f"| {_t(times.get('phase_repro'))} | Root cause identified |",
            f"| {_t(times.get('phase_fix'))} | Reproduced with a failing test |"]
    for a in r.get("attempts", []):
        dep = a.get("deploy")
        if dep:
            out.append(f"| {_t(dep['t_up'])} | Fix attempt {a['attempt']} deployed ({dep['version']}): {a['result']} |")
        else:
            out.append(f"| | Fix attempt {a['attempt']}: {a['result']} |")
    out += ["", "## Root cause", "", d.get("root_cause", "(no diagnosis)"), "",
            f"- **Culprit commit:** `{d.get('culprit_commit', '-')}`"
            + (" (matches ground truth)" if r.get("culprit_correct") else " (does not match ground truth)"
               if d else ""),
            f"- **Files:** {', '.join(d.get('files', []))}",
            "", "## How to reproduce", "", d.get("repro_steps", "-"), "",
            f"Expected error: `{d.get('expected_error', '-')}`", ""]
    if r.get("repro_test"):
        out += ["Repro test (`tests/test_incident.py`, kept in the repo):", "", _block(r["repro_test"], "python"), ""]

    for a in r.get("attempts", []):
        rg = a["red_green"]
        good = rg.get("good")
        out += [f"## Fix attempt {a['attempt']}: {a['result']}", "", a["summary"] or "", "",
                _block(a.get("diff", ""), "diff"), "",
                f"- Repro test on the **last good release**: "
                f"{'GREEN (passes, as it should)' if good else 'FAILS (test does not isolate the bug)' if good is False else 'n/a'}",
                f"- Repro test on the **old** code: {'RED (fails, as it should)' if rg['red'] else 'passes (does not reproduce)'}"
                + (f", same error as production (`{rg['matches_production_error']}`)"
                   if rg.get("matches_production_error") else ""),
                f"- Repro test on the **fix**: {'GREEN' if rg['green'] else 'still failing'}", ""]
        if rg["red"]:
            out += ["<details><summary>Red output (old code)</summary>", "", _block(rg["red_output"][-1500:]),
                    "", "</details>", ""]
        live = a.get("live")
        if live:
            c = live["client"]
            out += [f"- Live check ({live['watched_s']}s of real traffic after deploy):",
                    f"  - alerts: {', '.join(x['name'] for x in live['alerts']) or 'none'}",
                    f"  - original error still happening: {live['still_failing'] or 'no'}",
                    f"  - new errors (regressions): {live['new_errors'] or 'none'}",
                    f"  - crashes / OOM: {len(live['crashes'])}",
                    f"  - traffic: {c['rps']} rps, {c['error_rate']:.1%} errors, p95 {c['p95_ms']}ms", ""]
    rb = r.get("rollback")
    if r.get("escalated"):
        out += ["## Escalated to a human", "",
                "NightShift could not verify a fix, so it stopped and is handing the incident over with everything "
                "above: the diagnosis, the repro test and why each attempt failed.", ""]
        if rb and "error" in rb:
            out += [f"**Rollback FAILED:** {rb['error']}. Production may still be running a failed fix.", ""]
        elif rb:
            out += [f"Its own fixes were rolled back first ({len(rb['reverted'])} commit(s) reverted, deployed as "
                    f"{rb['version']}, `{rb['sha']}`), so production is back on the release that was running when "
                    f"it was paged. Error rate {rb['error_rate_before']:.1%} before the rollback, "
                    f"{rb['error_rate_after']:.1%} after. Code only: any migration a fix ran stays applied.", ""]
        else:
            out += ["No fix was deployed, so production was not touched.", ""]
    u = r.get("usage", {})
    out += ["## Cost", "", f"{u.get('calls', 0)} model calls, {u.get('prompt_tokens', 0)} prompt + "
                           f"{u.get('completion_tokens', 0)} completion tokens, {r.get('steps', 0)} agent steps.", ""]
    return "\n".join(out)
