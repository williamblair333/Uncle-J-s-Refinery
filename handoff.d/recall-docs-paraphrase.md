## 2026-12-26: a fair test for docs search

- How the questions were made: 30 random sections (fixed seed) from the docs in use, no changelogs, plans or proposals. Gemini wrote one question for each; a script checked for copied wording, and each was read against its section. One was dropped before scoring because no single page answers it.
- A change to docs search should be judged on both docs tracks. Measured on a copy of the tracked docs with jdocmunch's own `fastembed` provider, weight 0.35: natural questions 12 to 19 of 29, none lost; exact phrases 15 to 18 of 40, 7 gained and 4 lost, and the first hit is right less often (3 to 1).
- What it costs, on the main PC and 8,960 sections: 130 s for the first index, 13 s for a repeat, about 0.07 s more per search, 672 MB at the peak, and one model download. Not turned on yet.
