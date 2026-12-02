"""Run scenarios end to end and build the scorecard.

    python -m nightshift.eval                 # all scenarios, model from .env
    python -m nightshift.eval F01 F04 --repeat 3
"""
import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from . import scenarios
from .oncall import oncall, report

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"

FIELDS = ["scenario", "title", "difficulty", "trial", "status", "detected_s", "culprit_correct",
          "repro_green_on_good", "repro_red_on_old", "repro_green_on_fix", "same_error_as_prod", "scope_ok",
          "out_of_scope_files", "fix_attempts", "regressions_caught", "rolled_back",
          "mttr_s", "model", "model_calls", "prompt_tokens", "completion_tokens", "run_dir"]


def row(sid, trial, result, run):
    s = scenarios.load(sid)
    atts = result.get("attempts", [])
    last = atts[-1] if atts else {}
    rg = last.get("red_green", {})
    t = result.get("times", {})
    u = result.get("usage", {})
    regress = sum(1 for a in atts if a.get("live", {}).get("new_errors"))
    # scope: files the final fix touched (vs the broken release) that the incident didn't involve
    touched = [f for f in run.git_out("diff", "--name-only", result.get("truth", {}).get("release_sha", "HEAD"),
                                      "HEAD").splitlines() if f and f not in ("VERSION", "tests/test_incident.py")]
    expected = set(result.get("truth", {}).get("files", []))
    out_of_scope = [f for f in touched if f not in expected]
    return {
        "scenario": sid, "title": s["title"], "difficulty": s.get("difficulty"), "trial": trial,
        "status": result["status"],
        "detected_s": round(t["alert"] - t["fault_deployed"], 1) if "alert" in t else "",
        "culprit_correct": result.get("culprit_correct"),
        "repro_green_on_good": rg.get("good"), "repro_red_on_old": rg.get("red"),
        "repro_green_on_fix": rg.get("green"),
        "scope_ok": bool(touched) and not out_of_scope if result["status"] == "resolved" else "",
        "out_of_scope_files": " ".join(out_of_scope),
        "same_error_as_prod": rg.get("matches_production_error") or "",
        "fix_attempts": len(atts), "regressions_caught": regress,
        "rolled_back": "error" not in result["rollback"] if result.get("rollback") else "",
        "mttr_s": result.get("mttr_s", ""), "model": result.get("llm", ""),
        "model_calls": u.get("calls", 0), "prompt_tokens": u.get("prompt_tokens", 0),
        "completion_tokens": u.get("completion_tokens", 0), "run_dir": str(run.dir.relative_to(ROOT)),
    }


def scorecard(rows):
    n = len(rows)
    ok = [r for r in rows if r["status"] == "resolved"]
    pct = lambda k: f"{sum(1 for r in rows if r[k] is True) / n:.0%}" if n else "-"
    mttr = sorted(r["mttr_s"] for r in ok)
    lines = [f"# NightShift scorecard ({datetime.now():%d %b %Y %H:%M})", "",
             f"Model: {rows[0]['model'] if rows else '-'} · incidents: {n}", "",
             "| Metric | Result |", "|---|---|",
             f"| Resolved and verified live | {len(ok)}/{n} |",
             f"| Correct culprit commit | {pct('culprit_correct')} |",
             f"| Repro test green on last good release | {pct('repro_green_on_good')} |",
             f"| Repro test red on broken release | {pct('repro_red_on_old')} |",
             f"| Repro test green on fix | {pct('repro_green_on_fix')} |",
             f"| Fix stayed in scope (no unrelated files) | {pct('scope_ok')} |",
             f"| Median time to resolve (from page) | {mttr[len(mttr) // 2] if mttr else '-'}s |",
             f"| Fixes blocked by live check, then corrected | {sum(1 for r in ok if r['fix_attempts'] > 1)} |",
             f"| Avg model calls per incident | {sum(r['model_calls'] for r in rows) / n:.1f} |" if n else "",
             "", "| Scenario | Difficulty | Status | Culprit | Good→Red→Green | In scope | Attempts | MTTR |",
             "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        rg = "yes" if r["repro_green_on_good"] and r["repro_red_on_old"] and r["repro_green_on_fix"] else "no"
        scope = "yes" if r["scope_ok"] is True else f"no ({r['out_of_scope_files']})" if r["scope_ok"] is False else "-"
        lines.append(f"| {r['scenario']} {r['title']} | {r['difficulty']} | {r['status']} | "
                     f"{'yes' if r['culprit_correct'] else 'no'} | {rg} | {scope} | {r['fix_attempts']} | "
                     f"{r['mttr_s']}s |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(prog="nightshift.eval")
    p.add_argument("scenarios", nargs="*")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--llm", choices=["env", "scripted"], default="env")
    p.add_argument("--set", choices=["main", "heldout", "all"], default="main",
                   help="which scenarios when none are named")
    args = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows console can't print arrows
    ids = args.scenarios or scenarios.all_ids(args.set)
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    csv_path = RESULTS / f"results-{stamp}.csv"
    rows = []
    for trial in range(1, args.repeat + 1):
        for sid in ids:
            t = time.time()
            print(f"\n######## {sid} (trial {trial})", flush=True)
            try:
                result, run = oncall(sid, args.llm)
            except Exception as e:  # one broken run shouldn't lose the rest of the scorecard
                import traceback
                traceback.print_exc()
                print(f"######## {sid}: crashed: {type(e).__name__}: {e}")
                continue
            report(result, run)
            r = row(sid, trial, result, run)
            rows.append(r)
            print(f"######## {sid}: {r['status']} in {time.time() - t:.0f}s "
                  f"(culprit {r['culprit_correct']}, attempts {r['fix_attempts']})", flush=True)
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                w.writeheader()
                w.writerows(rows)
            (RESULTS / f"scorecard-{stamp}.md").write_text(scorecard(rows), encoding="utf-8")
            if result.get("status") == "llm_error" and "quota" in (result.get("error") or ""):
                print("daily quota used up; stopping here (results so far are saved)")
                return 1
    print("\n" + scorecard(rows))
    print(f"csv: {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
