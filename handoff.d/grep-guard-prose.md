## 2026-12-26: grep-guard lets prose searches through

- A filter counts as prose when it ends in an extension on PROSE_EXT (two copies, shell and Python: change both; the tests run the whole hook per extension). The first draft took any unknown extension for prose, which let `*.sql` through; `*.[mp]*`, `*.*` and `*.{md,py}` are still refused. A loop is judged by its real matches, links resolved, and by nothing else.
- Still refused: a glob with more than 200 matches (`handoff.d/*.md`), and a recursive search of an ignored folder such as `.venv`.
