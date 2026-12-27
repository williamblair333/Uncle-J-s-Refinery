## 2026-12-26: cards for Neon medium and Claude Sonnet 5.5

- **Added:** `docs/DELEGATION-CARDS.md` has cards for Gemini Neon at its medium setting (6 of 6 hard questions, in half the time of the high one) and Claude Sonnet 5.5 (5 of 6; it explains when told to return only JSON). The planner is unchanged.
- **Fixed:** `just delegate-bench` counts a right answer that stands on the last line after an explanation as "right, wrong format", as it already did for one in a code block. Of the saved results, only two of Sonnet's changed.
