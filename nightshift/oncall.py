"""End to end: break ShopLite, page the agent, let it fix, prove the fix, write the incident report.

    python -m nightshift.oncall F01                 # uses NIGHTSHIFT_LLM (default: local Ollama)
    python -m nightshift.oncall F02 --llm scripted  # pipeline test with a replayed plan, no key needed
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone

from . import scenarios, triage, verify
from .agent import Agent
from .lab import Run
from .llm import ChatClient, LLMError
from .tools import INCIDENT_TEST, Toolbox, last_good_sha

MAX_ATTEMPTS = 3


def _step(fn, *args):
    """Run an agent turn; a model/API failure ends the incident cleanly instead of crashing the run."""
    try:
        return fn(*args)
    except LLMError as e:
        return {"status": "llm_error", "summary": None, "error": str(e)}


_PROGRESS = None  # logs/oncall.jsonl of the current run; the dashboard tails it


def _say(t0, msg, stage="info", **data):
    print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)
    if _PROGRESS:
        with open(_PROGRESS, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "stage": stage, "msg": msg, **data}, default=str) + "\n")


def oncall(sid, llm_mode="env", port=8100, warmup=20, live_watch=45):
    scenario = scenarios.load(sid)
    run = Run(scenario["id"], port=port)
    run.prepare()
    global _PROGRESS
    _PROGRESS = run.logs / "oncall.jsonl"
    t0 = time.time()
    _say(t0, f"run dir {run.dir}", "started", scenario=scenario["id"], title=scenario["title"])
    result = {"scenario": scenario["id"], "title": scenario["title"], "status": "failed", "attempts": []}
    try:
        run.start_app()
        run.start_traffic(warmup=warmup)
        time.sleep(warmup + 4)
        run.deploy_scenario(scenario)
        t_fault = time.time()
        _say(t0, f"deployed fault {scenario['id']}: {scenario['title']}", "fault_deployed")
        while not run.monitor.alerts and time.time() - t_fault < 120:
            time.sleep(1)
        if not run.monitor.alerts:
            _say(t0, "no alert fired; nothing to do", "not_detected")
            result["status"] = "not_detected"
            return result, run
        time.sleep(4)  # let a little more evidence accumulate, like a human opening the laptop
        alerts = list(run.monitor.alerts)
        t_alert = alerts[0]["ts"]
        _say(t0, f"PAGED: {alerts[0]['name']}: {alerts[0]['summary']}", "paged", alert=alerts[0])

        llm = ChatClient() if llm_mode == "env" else None
        if llm_mode == "scripted":
            from .scripted import ScriptedLLM
            llm = ScriptedLLM(scenario["id"], run.truth)
        result["llm"] = llm.label
        _say(t0, f"agent: {llm.label}", "agent", llm=llm.label)

        packet, sigs = triage.packet(run, alerts)
        (run.dir / "packet.md").write_text(packet, encoding="utf-8")
        before_sigs, incident_sigs = sigs["before"], sigs["after"]
        broken_sha = run.git_out("rev-parse", "--short", "HEAD")
        good_sha = last_good_sha(run)

        tb = Toolbox(run)
        agent = Agent(llm, tb, run.dir / "agent_log.jsonl")
        outcome = _step(agent.start, packet)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if outcome["status"] != "ready":
                _say(t0, f"agent stopped without a fix ({outcome['status']}) {outcome.get('error', '')}", "agent_stopped",
                     status=outcome["status"])
                if outcome["status"] == "llm_error":
                    result["status"] = "llm_error"
                    result["error"] = outcome["error"]
                break
            _say(t0, f"attempt {attempt}: fix ready: {outcome['summary']}", "fix_ready", attempt=attempt)
            rg = verify.red_green(run, broken_sha, incident_sigs, good_sha)
            _say(t0, f"  repro test on last good release: {'GREEN' if rg['good'] else 'FAILS (bad)'}; "
                     f"on broken release: {'RED (fails, good)' if rg['red'] else 'passes (bad)'}; "
                     f"on fix: {'GREEN' if rg['green'] else 'still failing'}"
                     + (f"; same error as production: {rg['matches_production_error']}"
                        if rg["matches_production_error"] else ""), "red_green", attempt=attempt,
                 good=rg["good"], red=rg["red"], green=rg["green"], same_error=rg["matches_production_error"])
            rec = {"attempt": attempt, "summary": outcome["summary"], "red_green": rg,
                   "diff": run.git_out("diff", "HEAD")}
            if not (rg["red"] and rg["green"] and rg["good"] is not False):
                rec["result"] = "blocked: repro test not green->red->green"
                result["attempts"].append(rec)
                if attempt == MAX_ATTEMPTS:
                    break
                outcome = _step(agent.resume, "Final check failed: the repro test must PASS on the last good "
                                "release, FAIL on the broken release and PASS on your fix. Good release: "
                                f"{rg['good']}, red on broken: {rg['red']}, green on fix: {rg['green']}.\n"
                                + (rg["good_output"] if rg["good"] is False else rg["red_output"])[-800:])
                continue
            dep = verify.deploy_fix(run, outcome["summary"], attempt)
            rec["deploy"] = dep
            rec["diff"] = run.git_out("show", "--format=", dep["sha"])
            _say(t0, f"  deployed {dep['version']} ({dep['sha']}); watching live traffic {live_watch}s", "fix_deployed",
                 attempt=attempt, version=dep["version"], sha=dep["sha"], watch=live_watch)
            live = verify.live_check(run, dep["t_up"], before_sigs, incident_sigs, watch=live_watch)
            rec["live"] = {k: v for k, v in live.items() if k not in ("still_failing", "new_errors")}
            rec["live"]["still_failing"] = {s: d["count"] for s, d in live["still_failing"].items()}
            rec["live"]["new_errors"] = {s: d["count"] for s, d in live["new_errors"].items()}
            result["attempts"].append(rec)
            if live["ok"]:
                rec["result"] = "verified"
                result["status"] = "resolved"
                result["t_resolved"] = time.time()
                _say(t0, f"  VERIFIED: no alerts, no new errors, error rate {live['client']['error_rate']:.1%}, "
                         f"p95 {live['client']['p95_ms']}ms", "verified", attempt=attempt)
                break
            rec["result"] = "live check failed"
            _say(t0, "  live check FAILED: " + verify.feedback(live).splitlines()[1], "live_failed", attempt=attempt)
            if attempt == MAX_ATTEMPTS:
                break  # out of attempts: don't spend more model calls on a fix nobody will deploy
            outcome = _step(agent.resume, verify.feedback(live))

        deployed = [a for a in result["attempts"] if a.get("deploy")]
        if result["status"] != "resolved" and deployed:
            # never leave production worse than we found it: undo our fixes, then escalate with the evidence
            version = f"1.4.{2 + len(deployed)}"
            _say(t0, f"giving up: rolling back to the paged release ({broken_sha}) as {version}", "rolling_back")
            try:
                rb = verify.rollback(run, broken_sha, version)
                result["rollback"] = rb
                _say(t0, f"  rolled back ({rb['sha']}): error rate {rb['error_rate_before']:.0%} before, "
                         f"{rb['error_rate_after']:.0%} after; escalated to a human with the report",
                     "rolled_back", **{k: rb[k] for k in ("sha", "version", "error_rate_before", "error_rate_after")})
            except Exception as e:  # a failed rollback is itself something the human must know first
                result["rollback"] = {"error": str(e)}
                _say(t0, f"  ROLLBACK FAILED: {e}", "rollback_failed")
        if result["status"] != "resolved":
            result["escalated"] = True

        result.update({
            "diagnosis": tb.diagnosis, "truth": run.truth, "usage": llm.usage, "steps": agent.steps,
            "llm": llm.label, "model_switches": getattr(llm, "switches", []),
            "times": {"fault_deployed": t_fault, "alert": t_alert, **{f"phase_{k}": v for k, v in agent.marks.items()}},
            "repro_test": (run.repo / INCIDENT_TEST).read_text(encoding="utf-8")
            if (run.repo / INCIDENT_TEST).exists() else None,
        })
        if result["status"] == "resolved":
            result["mttr_s"] = round(result["t_resolved"] - t_alert, 1)
        d = tb.diagnosis or {}
        cs, ts_ = (d.get("culprit_commit") or "")[:7], (run.truth.get("culprit_sha") or "")[:7]
        result["culprit_correct"] = bool(cs and ts_ and (cs.startswith(ts_) or ts_.startswith(cs)))
        return result, run
    finally:
        run.close()
        (run.dir / "result.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")


def report(result, run):
    from .report import render
    md = render(result, run)
    path = run.dir / "incident_report.md"
    path.write_text(md, encoding="utf-8")
    return path


def main(argv=None):
    p = argparse.ArgumentParser(prog="nightshift.oncall")
    p.add_argument("scenario")
    p.add_argument("--llm", choices=["env", "scripted"], default="env",
                   help="env: provider from NIGHTSHIFT_LLM etc.; scripted: replay plan (pipeline test only)")
    p.add_argument("--port", type=int, default=8100)
    p.add_argument("--watch", type=int, default=45, help="seconds of live traffic to watch after a fix")
    args = p.parse_args(argv)
    if args.llm == "env":
        try:
            ChatClient()
        except LLMError as e:
            print(f"LLM not configured: {e}")
            return 2
    result, run = oncall(args.scenario, args.llm, args.port, live_watch=args.watch)
    path = report(result, run)
    print(f"\nstatus: {result['status']}"
          + (f", MTTR {result['mttr_s']}s" if "mttr_s" in result else "")
          + f", culprit correct: {result.get('culprit_correct')}")
    print(f"report: {path}")
    return 0 if result["status"] == "resolved" else 1


if __name__ == "__main__":
    sys.exit(main())
