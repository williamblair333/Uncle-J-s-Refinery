## 2027-01-01

### Fixed
- A Gitea token pasted in a prompt or staged for a commit is refused now. It is 40 hex characters with no prefix, and
  the guardrails package's list had no entry for that, so it got through, also as `GITEA_TOKEN=...`.
  `scripts/fix-guardrails-token.sh` adds the entry and `install-guardrails.sh` calls it. It needs a word like token
  right before the value, or a prompt with nothing else in it; on 17,771 real prompts and 238,000 committed lines it
  hit nothing.

### Changed
- `STANDARDS.md`: `deps-locked-and-committed` is done; no unused package is left in the main PC's venv.
