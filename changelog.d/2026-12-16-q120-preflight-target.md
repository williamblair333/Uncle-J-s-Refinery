## 2026-12-16 — preflight gate judges the repo a push acts on (q120)

- `scripts/preflight_gate.py`: a gate with `allowed_prefix` (push-runs-tests) skips a push that provably acts on
  another checkout, so `cd <other repo> && git push` or `git -C <other repo> push` from a Refinery session is no
  longer judged on the Refinery checkout. Proof is strict: the whole command must be
  `[cd DIR &&] git [-C DIR] push [plain args]` with DIR absolute or `./`/`../`, and git's own
  `rev-parse --show-toplevel` (compared by inode) must name a different checkout. Anything else keeps the gate.
- Codex adversarial review of the first cut found 11 bypasses (env-value `-C`, quote concatenation, quoted `~`,
  `cd -`, CDPATH, `cd X;`, nested config, empty `.git`, bind mount, inherited GIT_DIR, second push); each is a test.
