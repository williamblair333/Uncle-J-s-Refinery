## 2026-12-29: docs index check on worker accounts

- `healthcheck.sh` skips an empty docs index folder and only warns about a stale index on a worker account. The person or agent there refreshes it by hand with the printed command. A worker that has indexed other repos but not this one still fails with `jdocmunch-index-missing`.
