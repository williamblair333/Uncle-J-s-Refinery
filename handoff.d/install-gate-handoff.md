## 2026-12-26: installer changes need a clean install pass again

- Before handing over a branch that touches `install*.sh`, `hooks/`, a feature's installer or hooks, or a settings file: commit, then `bash scripts/clean-install-gate.sh` in that worktree. It needs Docker and takes a few minutes. A new commit needs a new run.
- `GITEA_PR_GATE_OVERRIDE=1` skips it and says so in the pull request.
