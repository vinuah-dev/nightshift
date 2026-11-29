# NightShift scorecard (29 Nov 2026 12:23)

Model: gemini:gemini-flash-lite-latest · incidents: 11

| Metric | Result |
|---|---|
| Resolved and verified live | 10/11 |
| Correct culprit commit | 100% |
| Repro test green on last good release | 91% |
| Repro test red on broken release | 91% |
| Repro test green on fix | 91% |
| Fix stayed in scope (no unrelated files) | 91% |
| Median time to resolve (from page) | 129.9s |
| Fixes blocked by live check, then corrected | 0 |
| Avg model calls per incident | 13.5 |

| Scenario | Difficulty | Status | Culprit | Good→Red→Green | In scope | Attempts | MTTR |
|---|---|---|---|---|---|---|---|
| F01 Coupon refactor crashes every order without a coupon | easy | resolved | yes | yes | yes | 1 | 173.3s |
| F02 Migration drops the index behind customer order history | hard | resolved | yes | yes | yes | 1 | 129.9s |
| F03 Renamed env var: app can't find its database and crash-loops | medium | resolved | yes | yes | yes | 1 | 125.3s |
| F04 Connection leak on 404 product pages exhausts the DB pool | medium | resolved | yes | yes | yes | 1 | 125.2s |
| F05 Unbounded thumbnail cache keyed by full URL leaks memory | medium | resolved | yes | yes | yes | 1 | 134.0s |
| F06 Date display change can't parse ISO timestamps on new orders | easy | resolved | yes | yes | yes | 1 | 102.3s |
| F07 Retrying card declines forever pins threads and DB connections | hard | resolved | yes | yes | yes | 1 | 211.0s |
| F08 Feature flag turns on a tax engine with missing regions | medium | resolved | yes | yes | yes | 1 | 196.6s |
| F01 Coupon refactor crashes every order without a coupon | easy | resolved | yes | yes | yes | 1 | 98.0s |
| F02 Migration drops the index behind customer order history | hard | resolved | yes | yes | yes | 1 | 126.3s |
| F03 Renamed env var: app can't find its database and crash-loops | medium | llm_error | yes | no | - | 0 | s |
