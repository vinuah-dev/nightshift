# NightShift scorecard (29 Nov 2026 02:06)

Model: gemini:gemini-flash-lite-latest · incidents: 8

| Metric | Result |
|---|---|
| Resolved and verified live | 8/8 |
| Correct culprit commit | 100% |
| Repro test red on old code | 100% |
| Repro test green on fix | 100% |
| Median time to resolve (from page) | 130.0s |
| Fixes blocked by live check, then corrected | 0 |
| Avg model calls per incident | 16.5 |

| Scenario | Difficulty | Status | Culprit | Red→Green | Attempts | MTTR |
|---|---|---|---|---|---|---|
| F01 Coupon refactor crashes every order without a coupon | easy | resolved | yes | yes | 1 | 194.8s |
| F02 Migration drops the index behind customer order history | hard | resolved | yes | yes | 1 | 123.6s |
| F03 Renamed env var: app can't find its database and crash-loops | medium | resolved | yes | yes | 1 | 130.0s |
| F04 Connection leak on 404 product pages exhausts the DB pool | medium | resolved | yes | yes | 1 | 108.5s |
| F05 Unbounded thumbnail cache keyed by full URL leaks memory | medium | resolved | yes | yes | 1 | 127.3s |
| F06 Date display change can't parse ISO timestamps on new orders | easy | resolved | yes | yes | 1 | 96.4s |
| F07 Retrying card declines forever pins threads and DB connections | hard | resolved | yes | yes | 1 | 192.1s |
| F08 Feature flag turns on a tax engine with missing regions | medium | resolved | yes | yes | 1 | 199.9s |
