# NightShift: the AI on-call engineer

When production breaks at 3 AM, someone still wakes up, reads logs, finds the bad commit, writes a fix and
hopes it worked. NightShift takes the page instead. It investigates, **reproduces the bug with a failing
test**, ships the smallest fix, and then **proves** the fix in live traffic before it closes the incident.

Built for Homingo Hackathon Edition 01 (statement B3, *The AI on-call engineer*).

## Results

8 real incidents injected into a running service, with an agent on a free Gemini model
(`gemini-flash-lite-latest`), all checks strict:

| Metric | Result |
|---|---|
| Incidents resolved and verified in live traffic | **8 / 8** |
| Correct culprit commit identified | **100%** |
| Repro test: green on last good release → red on broken release → green on fix | **100%** |
| Fix stayed in scope (touched only files the incident involved) | **100%** |
| Median time from page to verified fix | **144 s** |
| Half-fixes caught by the live check and then corrected | 1 (F05) |
| Average model calls per incident | 13 |

Full table: [results/2026-11-29_flash-lite.md](results/2026-11-29_flash-lite.md).

**Caveats.** These are 8 scenarios we wrote ourselves, each run once. Held-out scenarios (written after the
agent was frozen) and repeated trials are in progress.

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
```

Example: in F05 (memory leak) the first fix bounded the cache. Every test passed, but the live check saw
memory still climbing (213 MB vs 58 MB baseline) and rejected it. The second attempt removed the cache and
verified clean. In F02 a plain `git revert` would pass the tests but leave production slow, because the
dropped index stays dropped; the agent wrote a new migration instead.

## What's in the repo

| Path | What it is |
|---|---|
| `shoplite/` | The service under test: FastAPI + SQLite shop API with JSON logs, metrics, a DB pool, payments |
| `faults/` | 8 incident scenarios (bad deploys, a dropped index, config, connection and memory leaks, retry storm, feature flag), each with hidden ground truth |
| `nightshift/lab.py` | Spins up a fresh service with real git history (multiple authors, harmless decoy commits), traffic and a process supervisor, then deploys a fault |
| `nightshift/monitor.py` | Learns a baseline, alerts on error rate, latency, memory and service down |
| `nightshift/triage.py` | Deterministic incident packet: new error signatures, warning deltas, metrics, deploys, commits |
| `nightshift/agent.py`, `tools.py` | The phased agent and its scoped tools |
| `nightshift/verify.py` | Good→red→green checks, deploy, live regression watch |
| `nightshift/eval.py` | Runs every scenario and writes the scorecard |
| `nightshift/llm.py` | Any OpenAI-compatible model: Gemini, Groq, OpenRouter, Ollama (local), Anthropic |

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env              # add a free Gemini key from aistudio.google.com
python -m nightshift.llm check    # lists models your key can use and tests tool calling

python -m nightshift.lab run F04            # just break it and watch the alert
python -m nightshift.oncall F04             # full incident: page -> fix -> verified
python -m nightshift.eval                   # all scenarios -> results/
python -m nightshift.oncall F02 --llm scripted   # pipeline test with a replayed plan, no key needed
```

Each run lands in `runs/<time>-<scenario>/` with the repo, logs, `incident_report.md` and `result.json`.

## Guardrails

- The agent can only touch the service repo; it never sees `faults/` or the ground truth.
- Existing tests are read-only, so it can't "fix" a bug by weakening a test.
- Every fix ships on its own branch and is tagged; nothing deploys until the tests pass.
- The scorecard uses ground truth the agent never sees: culprit commit, files in scope.
