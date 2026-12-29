## 2026-12-29

- **Healthcheck: the fix printed for a broken docs index works.** It named `jdocmunch-reindex.sh`, which leaves a broken index as it is. It now prints the `index-local` command with `--rebuild`, and for an unreadable index file it first moves that file away.
- **Healthcheck: a worker account that has indexed other repos but not this one** skips the docs index check, as it does for other things not set up there. The main account still fails.
- **Healthcheck: a docs index file with the wrong kind of JSON** is reported as broken. Before, the check crashed on it, and a worker account read the crash as "no index".
