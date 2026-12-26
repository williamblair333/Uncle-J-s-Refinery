## 2026-12-25: fewer false refusals of Gemini briefs

- The refusals were read in context before the rules were written: 183 paths and 77 commands. A first version lost three real read requests; they're refused again and that wording has a test.
- Still refused: "then run `x`" inside the spec of a script Gemini must write. Its wording looks the same as a request. Put such a spec in a fence labelled `content`.
- Sessions that are already open keep the old rules until they restart (the delegate server loads them at start).
