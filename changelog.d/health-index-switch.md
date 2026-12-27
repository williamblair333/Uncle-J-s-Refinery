## 2026-12-27: health respects four more off switches

- **Fixed:** with the code re-index, docs re-index, memory sync or repo scout switched off in `state/disabled-features`, the health check still called its result stale: three failed and the scout warned. Each now says it's disabled on this host. A missing memory index and a broken docs index still fail.
