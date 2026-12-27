## 2026-12-26: Codex's 30-day limit is checked once a day

- **Fixed:** when Codex says its limit resets more than eight days from now, as on the free plan, `ask_codex` skips it for a day. It skipped it for one hour and tried again all day.
- The wait is a day, so a changed plan is noticed the next day.
