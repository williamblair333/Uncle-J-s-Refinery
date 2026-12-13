## 2026-12-12 — action guard: no publish, send or print from anatomy-lab sessions

- New PreToolUse hook `hooks/guardrails/action-guard.py` (QF 3.5, step 1a). It's content-blind: it decides on
  the tool name, working directory and paths, never on free text.
- A1 everywhere: any call naming `publish.mjs` is denied. A4 everywhere: nothing writes into the approved folder under a lab root.
- In lab sessions (cwd, `cd`/`pushd` or `git -C` inside `config/action-guard-roots.txt`): A2 denies artifact,
  connector, web and off-machine delegate tools; A3 denies `gh`, uploads, print and slicer commands, and pushes
  or uploads to hosts not in `~/.config/uj-guards/action-guard-push-hosts`.
  A3 also denies `ssh` and anything that points a push elsewhere for one call (`git -c`/`--config-env` with
  remote/url/include/insteadOf/sshCommand keys, `git config` writes to them (reads stay allowed), `GIT_CONFIG*`/`GIT_SSH*` variables).
  Commands inside `sh -c`, `eval`, `xargs` and `find -exec` are unpacked and checked; a shell reading stdin is denied.
- `scripts/action_guard_install.py check|install|uninstall` and `scripts/action_guard_bench.py`. Not installed by
  this change.
