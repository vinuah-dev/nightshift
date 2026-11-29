# NightShift scorecard (29 Nov 2026 11:49)

Model: gemini:gemini-flash-lite-latest · incidents: 6

| Metric | Result |
|---|---|
| Resolved and verified live | 6/6 |
| Correct culprit commit | 100% |
| Repro test green on last good release | 100% |
| Repro test red on broken release | 100% |
| Repro test green on fix | 100% |
| Fix stayed in scope (no unrelated files) | 100% |
| Median time to resolve (from page) | 127.2s |
| Fixes blocked by live check, then corrected | 0 |
| Avg model calls per incident | 16.5 |

| Scenario | Difficulty | Status | Culprit | Good→Red→Green | In scope | Attempts | MTTR |
|---|---|---|---|---|---|---|---|
| H01 New analytics code requires a header old clients never send | easy | resolved | yes | yes | yes | 1 | 110.8s |
| H02 Synchronous call to a slow BIN service inside checkout starves the DB pool | medium | resolved | yes | yes | yes | 1 | 116.1s |
| H03 Config change shrinks the DB pool to 1 connection | medium | resolved | yes | yes | yes | 1 | 127.2s |
| H04 Column rename migration with only half the queries updated | hard | resolved | yes | yes | yes | 1 | 263.6s |
| H05 New import of a package that isn't installed: crash loop on deploy | easy | resolved | yes | yes | yes | 1 | 114.2s |
| H06 Order-history join on the wrong column scans every order item | hard | resolved | yes | yes | yes | 1 | 225.2s |
