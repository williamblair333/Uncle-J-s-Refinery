## 2026-12-14 — q89

- Correction (worker): the #731 override reason "an empty schedule set fails every section" was wrong
  (`_names_commands(text, set())` is True). The real causes were the argv `crontab -l` false positive and a
  missing `### Runbook` heading (also missing in #733's section, fixed there).
- Lesson: a runbook section must sit under `## Runbook` / `### Runbook`; check with `_runbook_sections`.
