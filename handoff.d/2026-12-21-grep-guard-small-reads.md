## 2026-12-21 — Hook overhead, item 7: the code-search guard allows small reads

- Named-file reads of up to 16 KB per command now pass; tree searches and big dumps stay blocked. Details:
  `changelog.d/2026-12-21-grep-guard-small-reads.md`.
- Item 2 (long sessions) needs no PR. `~/.claude/settings.json` pins every model's `autoCompactWindow` to 1,000,000.
  Lowering it to about 300,000 would save an estimated 27 to 30% of total cost. It's an explicit choice, so William
  decides: `/autocompact 300k`.
- Next: item 3 (background notices), then 8 (unused skills and long rules). Item 9 waits until after 2026-12-23.
