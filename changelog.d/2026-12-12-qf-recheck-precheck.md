## 2026-12-12 — QF 3.4: numerals pre-check in code

- `recheck.py check` decides most of check N without a model. It compares SOURCE.md's front-matter `numerals:` list
  with `numerals.json`: an extra numeral, a missing one, an unnamed group (`box3`) or a duplicate part FAILs, and
  identical names PASS. Each records checker `code`. Heretic runs only when names differ or SOURCE.md has no list.
