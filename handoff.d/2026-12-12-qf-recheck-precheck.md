## 2026-12-12 — QF 3.4 numerals pre-check

- The proof plan changes: `qf/fault-numeral` should now FAIL in code (checker `code`) before any model runs. Keep
  one Heretic-judged proof as well.
- Code never decides PASS. Open question for the manager: memweave's SOURCE.md body never uses its numerals in prose
  (only the front-matter list does), so a real memweave batch will FAIL N until its description says which part each
  numeral is.
