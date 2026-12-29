## 2026-12-29

- **Healthcheck: the docs index on a worker account.** A docs index folder with no index in it is now skipped there, like a missing folder, and a stale index is a warning that prints the command to refresh it, since no job on such an account does. On the main account both still fail.
- **Healthcheck: a missing docs index prints a fix that works.** It named `jdocmunch-reindex.sh`, which only refreshes indexes that already exist; it now prints the `index-local` command.
