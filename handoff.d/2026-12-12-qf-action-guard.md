## 2026-12-12 — QF 3.5 step 1a: action guard (code only, not installed)

`hooks/guardrails/action-guard.py` blocks outbound actions from anatomy-lab sessions and overwrites of approved
sheets from any session. Rules A1-A4, install, uninstall and the named residuals are in docs/RUNBOOKS.md "Action guard".

- Tests: `tests/test_action_guard.py`, `tests/test_action_guard_install.py`. Red-on-old checked for the lab-move
  (`cd`/`git -C`) fix, the unparseable-shell fallback, the upload host allowlist, option-value URL skipping, and the
  manager's review findings (push redirect through `git -c`, `--config-env`, `git config`, `GIT_CONFIG*`/`GIT_SSH*`,
  `--receive-pack`/`--exec`; `ssh`): 17 tests red on 92a73ae.
- `scripts/action_guard_install.py uninstall` removes the entry and symlink, keeps other settings and the push-hosts file.
- 7-day replay (`scripts/action_guard_bench.py`, with the push-hosts file): 19,155 calls, 8 denies, all intended
  (4 A1 mentions of the publisher, 4 A3 curl uploads whose URL is a shell variable); unchanged after the round-2 wrapper unpacking (19,199 calls). The first build denied 259
  ordinary commands with unbalanced quotes; fixed and pinned by tests.
- Second review (Codex false-positive pass, reproduced by the manager): `git config <remote key>` with no value is a read and is allowed; writes (value, --add, --unset*, --replace-all, sections, set/unset, --file) stay denied.
- Not done here: wiring into install.sh / `just doctor` self-heal (that installs it, so it waits for the manager's
  install decision); the anatomy-lab data-map residual line (anatomy-lab PR).
- Limit: interpreter uploads/writes, globbed publisher names, run-time URLs and script files get past it (`sh -c`, `eval`, `xargs`, `find -exec` are unpacked). Listed in the runbook.
