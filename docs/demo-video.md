# Demo video plan (about 3 minutes)

Record the screen at 1440×900 or larger, with the browser on `http://127.0.0.1:8200`.

## Before you record

```bash
python -m nightshift.llm check        # key works, model answers with tool calls
python -m nightshift.dashboard        # leave running
```

Set `NIGHTSHIFT_MODEL=gemini-flash-lite-latest` in `.env` for the recording. It is the model that produced
every number in the README, and it is fast. The bigger model is slow and often rate-limited on the free tier.

Do one practice run of F04 first, so the seed database is cached and nothing is slow on camera.

## Script

**0:00 – 0:20 · The problem.** Talk over the empty dashboard.
"When production breaks at 3 AM, someone wakes up, reads logs, finds the bad commit, writes a fix and hopes
it worked. NightShift takes that page instead, and it has to *prove* its fix before it closes the incident."

**0:20 – 0:40 · Break it.** Pick **F04 · Connection leak on 404 product pages** and click
**Break it & page NightShift**. Point at the "Now" line: ShopLite is serving about 75 requests a second, and
the monitor is learning a baseline. Mention that the git history is realistic: several authors, and harmless
commits mixed in, so the newest commit isn't automatically the culprit.

**0:40 – 1:00 · The page.** The red line (bad release) appears, then latency and errors climb, and the
orange line (paged) follows about 15 s later. Hover the chart to show the readout (pool in use, slowest route).

**1:00 – 1:50 · The agent works.** Scroll the agent feed as it fills.
- Investigate: logs, `git_show` of suspicious commits, the database. Then `submit_diagnosis` names the
  culprit commit.
- Reproduce: `write_repro_test`. If it shows **rejected**, say why. That guardrail is the point: a test that
  also fails on the last good release isn't testing this bug.
- Fix: the smallest edit, then the full test suite.

**1:50 – 2:20 · The proof.** Open "Proof the fix works":
- The same test PASSES on the last good release, FAILS on the broken release (with the same exception as
  production), and PASSES with the fix.
- The green line marks the fix deployed on its own branch. Then 45 s of live traffic: no alerts, the
  original error is gone, no new error signatures, no crash.
- Show the diff and the "Graded against hidden ground truth" card (the agent never sees it).

**2:20 – 2:40 · When the first fix isn't enough.** Click the F05 run from 28 Nov
(`20261128-205249-F05`). The first fix bounded the cache and passed every test, but the live check saw
memory still climbing and rejected it. The second fix verified clean.

**2:40 – 2:50 · When it can't fix it.** Click the F02 run marked **Escalated** (`20261202-111704-F02`). It
rolls back its own fix, so production is never left worse than it was, and escalates to a human with the
report.

**2:50 – 3:00 · Numbers.** Cut to the README results table:
- 18/18 on the main set and 6/6 on the held-out set, which was written after the agent was frozen
- correct culprit every time, every fix in scope
- about 2 minutes from page to verified fix
- all on a free model.

## Tips

- If a live run takes long, cut the waiting in editing. Don't speed up the charts; the timestamps are the
  evidence.
- Keep the terminal off screen. The dashboard tells the whole story.
- Upload to YouTube (unlisted is fine) or Google Drive with link sharing on.
