## 2026-12-26: private paths with Markdown around them

- Follow-up to delegate-relative-paths; agent's review of #1002 found that `**priv/x**`, `#priv/x` and `see:priv/x` got through.
- Still open: a relative path with a space in it isn't recognised as one path. The jail hides the file from agy either way.
- A leading underscore counts as Markdown only with a closing one: mtw2 has a real `_review/` folder. A replay over 1,525 real calls changes no answer against #1002.
- The `audit-sample` idea is settled in STANDARDS.md: a second run over five November-December merges found nothing to fix, so it won't run weekly.
- The `spc-limits` idea is dropped in STANDARDS.md: weekly failure rates swing too much for a control limit to flag the known bad week.
- The `foqa-transcript-sweep` idea is dropped too: its score mostly finds long sessions, and counting prompts finds more complaints.
