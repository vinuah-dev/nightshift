> **Day-1 plan, kept for the record.** Some of it changed while building: the eval ended up with 8 main and
> 6 held-out scenarios rather than 20+, and there is no human baseline. The [README](../README.md) describes
> what was actually built and measured.

# B3 · The AI on-call engineer: build plan

Homingo Hackathon Edition 01 · Automation track · submissions close **6 Dec 2026**

Working name: **NightShift**. It's an agent that gets paged, finds the root cause, ships the fix, and proves it worked.

## What judges score, and how we answer each

| Judging point | Our answer |
|---|---|
| Works live on a real problem | A real running service gets broken live during the demo, and the agent fixes it on screen |
| Evidence, measured | A scorecard over 20+ injected incidents: root-cause accuracy, fix rate, time to fix, cost per incident, plus a human baseline |
| Ambition | End to end: alert → investigation → patch → tests → deploy → verified recovery → incident report |
| Company potential | Teams already pay for PagerDuty and Datadog. This replaces the person who gets woken up, not the dashboard |

## Architecture

```
 target app (ShopLite)  ──logs/metrics──▶  monitor  ──alert──▶  agent  ──▶  fix branch + tests + redeploy
        ▲                                                         │
        └────────────── verify: health + metrics recover ◀────────┘
                                   │
                           dashboard (timeline, reasoning, before/after graphs, report)
```

1. **ShopLite (the target app).** A small FastAPI shop with an orders API, SQLite, a background worker and a mock payment provider. It writes structured JSON logs and a metrics file (latency, error rate, queue depth, memory). No Docker needed.
2. **Fault library.** 20+ scenarios. Each one is a patch, config change or load script, plus a ground-truth file saying the real root cause (file, line, category). Examples:
   - bad deploy: a None crash in checkout
   - missing DB index, so latency climbs
   - connection pool exhaustion
   - wrong env var after a config change
   - memory leak in the worker
   - payment provider starts returning 429
   - bad migration drops a column
   - timezone bug in order dates
   - cache never expires
   - infinite retry loop
   - log disk filling up
   - N+1 query
   - feature flag misconfig
3. **Monitor.** Watches the metrics and fires an alert when error rate or latency crosses a threshold.
4. **Agent.** A Claude tool-use loop with these tools: `search_logs`, `get_metrics`, `git_log`, `git_diff`, `read_file`, `grep`, `run_tests`, `apply_patch`, `rollback`, `restart`, `check_health`.
   - Safety: every fix goes on a branch, and nothing ships unless the tests pass.
   - "Rollback first" applies when a deploy happened just before the alert.
   - There's an approve mode (a human clicks ship) and an auto mode.
5. **Prove it, the way a developer would.** No fix ships without all four steps:
   1. **Root cause + repro steps.** The agent writes down what broke and why, the exact request or steps that trigger it, and the error it gives (for example `POST /orders` without a coupon gives `AttributeError: 'NoneType' object has no attribute 'strip'`).
   2. **Repro test, red on the old version.** It turns those steps into a pytest test (`tests/test_incident_<id>.py`) and runs it on the broken commit. The test **must fail with the same error** seen in the logs. If it doesn't, the diagnosis is wrong and the agent goes back to investigating.
   3. **Green on the new version.** It applies the fix and runs the same test again. It must pass now.
   4. **No new errors (regression check).**
      - The full test suite passes.
      - After the fix is deployed, live traffic runs for a while.
      - The agent compares error signatures (exception type + file:line) against the baseline from before the incident. Any error that wasn't there before counts as a regression: the fix gets blocked and the agent either retries or rolls back.
      - Metrics (error rate, p95, memory) have to return to the baseline.
   - The repro test stays in the repo, so the same bug can't come back silently.
   - The lab also keeps its **own hidden check** for every scenario, which the agent can't see. It's used to judge whether the fix really works, so the scorecard doesn't just trust the agent's own word.
6. **Incident report.** It covers: what happened, impact (which routes, how many errors, for how long), root cause, culprit commit, repro steps, the fix diff, red→green test output, regression check result, and follow-ups.
7. **Dashboard.** A live incident timeline, the agent's steps, before/after charts, the red→green test result, and the incident report.

## Evidence (the part that wins)

- An `eval` command runs every scenario 3 times from a clean state and writes `results.csv` plus a scorecard page.
- Metrics:
  - root cause correct (matches ground truth)
  - fix shipped and verified
  - time to resolve
  - tool calls per incident
  - API cost per incident
  - wrong-fix rate
  - repro rate (repro test red on old, green on new)
  - regressions caught (fixes that the regression check blocked)
- **Held-out set:** 6 scenarios written *after* the agent is finished, so we can show it isn't tuned to the test.
- **Human baseline:** 2–3 friends each solve 3 scenarios with the same logs. We record their time and compare it to the agent's.
- **Live:** judges pick a fault from the list, or type their own bad change, and the agent handles it.

## Timeline

| Dates | Work |
|---|---|
| 27–28 Nov | ShopLite + logs/metrics + monitor, first 8 fault scenarios |
| 29 Nov–1 Dec | Agent loop + tools + verify step, works on the first 8 |
| 2 Dec | Remaining scenarios, eval harness, first scorecard |
| 3 Dec | Dashboard, approve/auto modes, held-out set, human baseline |
| 4 Dec | Deploy live (Render), fix whatever the scorecard exposed |
| 5 Dec | Demo video, README with results, deck |
| 6 Dec | Buffer, submit |

## Stack

Python 3.11, FastAPI, SQLite, Claude API (`claude-sonnet-5-5` for the loop; try `claude-opus-5-5` on the hard cases and report both), a plain HTML/JS dashboard, Render for the live version. Own public GitHub repo.

## Open decisions

- Anthropic API key: needed from day 1 for the agent.
- Team: solo or with teammates (affects the human baseline and the split of work).
