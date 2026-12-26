## 2026-12-26: grep-guard lets prose searches through

- A filter counts as prose when its extension is literal and isn't source; `*.[mp]*`, `*.*` and `*.{md,py}` are still refused. A loop is judged by its real matches, links resolved, and by nothing else.
- Still refused: a glob with more than 200 matches (`handoff.d/*.md`), and a recursive search of an ignored folder such as `.venv`.
