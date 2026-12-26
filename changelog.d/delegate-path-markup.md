## 2026-12-26

- The delegate tools now also refuse a private path with Markdown or a label around it (`**review/x.md**`, `#review/x.md`, `see:review/x.md`).
- Not refused: a folder whose own name starts with an underscore (`_review/x.md`).
- The `audit-sample` idea is settled in STANDARDS.md: a second run over five November-December merges found nothing to fix, so it won't run weekly.
- The `spc-limits` idea is dropped in STANDARDS.md: weekly failure rates swing too much for a control limit to flag the known bad week.
- The `foqa-transcript-sweep` idea is dropped too: its score mostly finds long sessions, and counting prompts finds more complaints.
