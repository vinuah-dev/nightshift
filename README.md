# NightShift: the AI on-call engineer

When production breaks at 3 AM, someone still wakes up, reads logs, finds the bad commit, writes a fix and
hopes it worked. NightShift takes the page instead. It investigates, **reproduces the bug with a failing
test**, ships the smallest fix, and then **proves** the fix in live traffic before it closes the incident.

Built for Homingo Hackathon Edition 01 (statement B3, *The AI on-call engineer*).

**▶ Try it in the browser, nothing to install: [nightshift-five-roan.vercel.app](https://nightshift-five-roan.vercel.app)**
Every incident behind the numbers below, recorded from real runs: the production charts, every step the agent
took, the proof that the fix works, and the grade against hidden ground truth. Start with the ★ run: its first
fix passed every test and was still rejected by the live check; the second fix verified.

[![NightShift dashboard](docs/img/dashboard.png)](https://nightshift-five-roan.vercel.app)

[Demo video (3 min)](https://nightshift-five-roan.vercel.app/nightshift-demo.mp4) · Pitch deck:
[PDF](docs/NightShift-pitch.pdf) · [PowerPoint](docs/NightShift-pitch.pptx)

## Results

Incidents injected into a running service under live traffic. The agent ran on a **free** Gemini model
(`gemini-flash-lite-latest`) with every check strict.

| | Main set (8 scenarios × up to 3 trials) | **Held-out set** (6 new scenarios, 1 trial) |
|---|---|---|
| Resolved and verified in live traffic | **18 / 18** | **6 / 6** |
| Correct culprit commit | 18 / 18 | 6 / 6 |
| Repro test green on last good → red on broken → green on fix | 18 / 18 | 6 / 6 |
| Fix stayed in scope (only files the incident involved) | 18 / 18 | 6 / 6 |
| Median time from page to verified fix | 128 s | 122 s |
| Slowest | 228 s | 264 s |
| Half-fixes caught by the live check, then corrected | 1 | 0 |
| Model calls per incident (avg) | 13.4 | 16.5 |

**Held-out means held out.** The agent code was frozen and tagged
[`agent-v1`](https://github.com/vinuah-dev/nightshift/releases/tag/agent-v1) *before* the held-out scenarios
were written, and it did not change before they ran. They cover bug types the agent had never seen: a
missing request header, a slow synchronous dependency, a shrunken connection pool, a half-finished column
rename, an uninstalled package, and a join on the wrong column. Two of them (H04, H06) are hard: H04 can't
be fixed by reverting code, because the migration has already renamed the production column.

One more main-set trial (F03, trial 2) did not finish because the free model's daily quota ran out. It is
counted as unfinished, not as resolved.

Raw data: [main](results/2026-11-29_flash-lite.md) · [repeats](results/2026-11-29_flash-lite_repeats.md) ·
[held-out](results/2026-11-29_flash-lite_heldout.md) · [re-check after adding the dashboard and rollback, 2 Dec: 8/8](results/2026-12-02_flash-lite_recheck.md) · CSVs alongside.

**When it fails.** In an extra H04 run outside the eval (2 Dec), the stronger model hit rate limits and fell
back to Flash-Lite. Attempt 1 reverted the code, and the live check caught it: the production column was
already renamed, so 40% of requests still failed. Attempt 2 rewrote the old migration in place, and the
service went down under load, which the live check also caught. Then the agent ran out of steps. That run
is why NightShift now rolls back its own fixes and escalates when it can't verify one.

**Caveats.** We wrote all the scenarios ourselves, and the service is a realistic but small app. The
numbers show the method works end to end with proof attached; they are not a benchmark of real-world
incident coverage. Latency faults depend on the machine: on a fast machine F02's slowdown (a dropped index)
can stay under the monitor's alert threshold, so nothing gets paged.

## How an incident goes

```
fault deployed ──▶ monitor alerts (13–27 s) ──▶ triage packet (no LLM)
                                                     │
        ┌────────────────────────────────────────────┘
        ▼
  INVESTIGATE  logs, tracebacks, metrics vs baseline, deploys, git diffs, read-only SQL
        ▼        → root cause + culprit commit + repro steps
  REPRODUCE    writes tests/test_incident.py
        ▼        must PASS on the last good release and FAIL on the broken one (same error as prod)
  FIX          smallest change; existing tests are read-only
        ▼
  VERIFY       repro test green on fix · full suite green · deploy
                 · watch live traffic: no alert, original error gone, no NEW error signature,
                   no crash/OOM; failure goes back to the agent as feedback
        ▼
  REPORT       timeline, root cause, repro steps, diff, test output, live check
               (3 failed attempts → roll back its own fixes, escalate to a human)
```

Example: in F05 (memory leak) the first fix bounded the cache. Every test passed, but the live check saw
memory still climbing (213 MB vs 58 MB baseline) and rejected it. The second attempt removed the cache and
verified clean. In F02 a plain `git revert` would pass the tests but leave production slow, because the
dropped index stays dropped; the agent wrote a new migration instead.

## What's in the repo

| Path | What it is |
|---|---|
| `shoplite/` | The service under test: FastAPI + SQLite shop API with JSON logs, metrics, a DB pool, payments |
| `faults/` | 8 main scenarios (bad deploys, a dropped index, config, connection and memory leaks, retry storm, feature flag) and 6 in `faults/heldout/`, each with hidden ground truth |
| `nightshift/lab.py` | Spins up a fresh service with real git history (multiple authors, harmless decoy commits), traffic and a process supervisor, then deploys a fault |
| `nightshift/monitor.py` | Learns a baseline, alerts on error rate, latency, memory and service down |
| `nightshift/triage.py` | Deterministic incident packet: new error signatures, warning deltas, metrics, deploys, commits |
| `nightshift/agent.py`, `tools.py` | The phased agent and its scoped tools |
| `nightshift/verify.py` | Good→red→green checks, deploy, live regression watch |
| `nightshift/eval.py` | Runs every scenario and writes the scorecard |
| `nightshift/dashboard.py`, `static/` | Live incident dashboard and replay of past runs |
| `site/` | Static export of every finished run (the hosted demo), from `scripts/export_site.py` |
| `scripts/record_demo.py` | Records the demo video from a live incident, with captions and voice-over |
| `docs/` | Pitch deck, demo video plan, and the day-1 build plan |
| `nightshift/llm.py` | Any OpenAI-compatible model: Gemini, Groq, OpenRouter, Ollama (local), Anthropic |

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env              # add a free Gemini key from aistudio.google.com
python -m nightshift.llm check    # lists models your key can use and tests tool calling

python -m nightshift.lab run F04            # just break it and watch the alert
python -m nightshift.oncall F04             # full incident: page -> fix -> verified
python -m nightshift.eval                   # main scenarios -> results/
python -m nightshift.eval --set heldout     # held-out scenarios
python -m nightshift.oncall F01 --llm scripted   # pipeline test with a replayed plan, no key needed

python -m nightshift.dashboard              # http://127.0.0.1:8200
```

### Dashboard

`python -m nightshift.dashboard` opens a live view of every incident. Pick a scenario, press
**Break it & page NightShift**, and watch:

- production signals (slowest route p95, error rate, memory) against the pre-fault baseline, with the
  bad release, the page and each fix deploy marked
- the agent's tool calls as they happen, grouped by phase, with the guardrails' verdicts
  (a repro test that also fails on the last good release is *rejected*)
- the proof: the repro test on the last good release, the broken release and the fix, then the live check
- after the incident closes, the grade against the hidden ground truth

It reads only the files each run writes, so past runs (including every eval run) replay the same way.
`python scripts/export_site.py` writes the same view of the finished runs as a static site (`site/`), which is
what the hosted demo is; browse it locally with `python -m http.server -d site 8000`.

Each run lands in `runs/<time>-<scenario>/` with the repo, logs, `incident_report.md` and `result.json`.

## Guardrails

- The agent can only touch the service repo; it never sees `faults/` or the ground truth.
- Existing tests are read-only, so it can't "fix" a bug by weakening a test.
- Every fix ships on its own branch and is tagged; nothing deploys until the tests pass.
- If it runs out of attempts, it **rolls back its own fixes** to the release that was live when it was
  paged, so production is never left worse than it found it, and escalates to a human with the report
  (diagnosis, repro test, why each attempt failed).
- The scorecard uses ground truth the agent never sees: culprit commit, files in scope.

## Where this goes

The hard part of handing on-call to an AI isn't writing a patch; it's trusting it. NightShift's answer is that
every fix comes with its own evidence: a test that reproduces the incident, the same test passing on the fix,
and a live check against production signals. That evidence is what makes it usable by a real team.

- **Plug into the alerting teams already have.** The monitor here is the stand-in for PagerDuty, Opsgenie,
  Datadog or Sentry: an alert webhook starts an incident, and logs, metrics and deploys come from the same
  sources an engineer would read.
- **Pull request mode.** Instead of deploying, open a PR with the repro test, the fix, the live-check plan
  and the incident report, so a human approves the merge. Autonomy can then be turned up per service, from
  "draft a PR" to "deploy and verify" for low-risk fixes.
- **Who pays for it.** Teams too small for a 24/7 SRE rotation, where one engineer is always on call. The
  value is measurable from their own history: time from page to verified fix, and pages nobody had to wake
  up for.
- **What has to be proven next.** Real codebases are bigger and messier than ShopLite. The next step is
  running the same eval on incidents replayed from real services, with the same hidden-ground-truth grading.

## License

MIT, see [LICENSE](LICENSE).
