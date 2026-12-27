## 2026-12-26: Gemini reviews in about half the time

- **Changed:** `ask_agy(task="review")` tries Gemini Neon at medium first, then at high. Both found all 17 planted bugs in four harder reviews without a false alarm; medium took 4 minutes and high 8. The planner knows medium too.
- **Added:** those four reviews are in `just delegate-bench`. With a bug that spans two lines counted on either line, Codex at high effort found 34 of 34 (asked twice), not the 32 reported before.
- **Fixed:** the bench's median time counted a refused call as 0 seconds, so a model that was often refused looked fast.
