# NightShift scorecard (29 Nov 2026 02:37)

Model: gemini:gemini-flash-lite-latest · incidents: 8

| Metric | Result |
|---|---|
| Resolved and verified live | 8/8 |
| Correct culprit commit | 100% |
| Repro test green on last good release | 100% |
| Repro test red on broken release | 100% |
| Repro test green on fix | 100% |
| Fix stayed in scope (no unrelated files) | 100% |
| Median time to resolve (from page) | 144.5s |
| Fixes blocked by live check, then corrected | 1 |
| Avg model calls per incident | 13.2 |

| Scenario | Difficulty | Status | Culprit | Good→Red→Green | In scope | Attempts | MTTR |
|---|---|---|---|---|---|---|---|
| F01 Coupon refactor crashes every order without a coupon | easy | resolved | yes | yes | yes | 1 | 103.7s |
| F02 Migration drops the index behind customer order history | hard | resolved | yes | yes | yes | 1 | 125.9s |
| F03 Renamed env var: app can't find its database and crash-loops | medium | resolved | yes | yes | yes | 1 | 107.0s |
| F04 Connection leak on 404 product pages exhausts the DB pool | medium | resolved | yes | yes | yes | 1 | 227.6s |
| F05 Unbounded thumbnail cache keyed by full URL leaks memory | medium | resolved | yes | yes | yes | 2 | 220.5s |
| F06 Date display change can't parse ISO timestamps on new orders | easy | resolved | yes | yes | yes | 1 | 112.8s |
| F07 Retrying card declines forever pins threads and DB connections | hard | resolved | yes | yes | yes | 1 | 197.6s |
| F08 Feature flag turns on a tax engine with missing regions | medium | resolved | yes | yes | yes | 1 | 144.5s |
