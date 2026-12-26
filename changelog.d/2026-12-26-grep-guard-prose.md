## 2026-12-26

- `grep-guard` no longer refuses a search that can only read prose or data: `grep -r --include=*.md`, and a loop over a glob whose matches are all non-source files. Only listed prose and data extensions count; any other (`*.sql`, `*.cs`) is refused as before. In a replay of 1,786 real commands that removes 26 of 220 refusals and adds none.
