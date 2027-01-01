## 2027-01-01

- Standard docs-match-code: 14 sentences in CLAUDE.md about our own scripts and 38 in README.md are
  checked now. Two claims in README.md were wrong (token counts, agy's servers) and are corrected.
- Finish check: a `MEASURED` line in the wrong form makes the results file unproven (found in the review of #1095).
- Standard skills-red-green: a new skill can't come in without its recorded test. The 55 skills that only a person can
  start are still untested; three of them were used, once each, in the transcripts on the main PC.
- Alternatives gate: four more `git clone` options that take a value are known, so their value isn't taken for the target.
- STANDARDS.md: clean-machine-gate is done (the CI job ran in full on #1093). The evidence of behaviour-bench-per-hook,
  docs-match-code and skills-red-green is brought up to date; they stay partial, each with what is left.
