## 2026-12-22 — paste-ready: clean files for text you paste elsewhere

After the merge run `bash scripts/skill-link.sh` once so sessions can see the new skill. Known limit: a wrapped line that happens to start with `#`, `>` or `- ` is read as a heading, quote or list item.
