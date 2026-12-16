## 2026-12-16 — auto-maintain clone checks accept uv's interpreter links

- agent's clone venv (f6 run 2) is built by `uv venv --python /usr/bin/python3`. That makes `.venv/bin/python` an
  absolute link to `/usr/bin/python3.13`, and `python3` / `python3.13` links to `python`. `clone_check_paths` and
  `clone_runtime_digest` refused every link that resolves outside RUN_ROOT. So agent's 03:00 PR-only run would have
  stopped at startup with "clone symlink escapes RUN_ROOT", and every post-upgrade check would have been skipped as
  "clone code differs".
- `venv_interpreter_link_ok` now allows exactly those links: directly in `.venv/bin` or `.venv-memweave/bin`, named
  `python`, `python3` or `python3.N`, and resolving to a root-owned regular file `/usr/bin/python3.N`. Every other
  escaping link is still refused.
- agent's runner picks this up at 03:00, because `agent-runner-update.sh` fast-forwards to main before auto-maintain runs.
