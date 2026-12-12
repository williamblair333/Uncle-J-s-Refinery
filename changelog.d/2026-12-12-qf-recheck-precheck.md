## 2026-12-12 — QF 3.4: numerals pre-check in code

- `recheck.py check` decides check N's failures without a model. It compares SOURCE.md's front-matter `numerals:`
  list with `numerals.json`: an extra numeral, a missing one, an unnamed group (`box3`) or a duplicate part FAILs
  with checker `code`.
- Code never decides PASS. Both lists come from the builder, so when they agree Heretic still reads the description's
  prose body (front matter stripped) against the map.
