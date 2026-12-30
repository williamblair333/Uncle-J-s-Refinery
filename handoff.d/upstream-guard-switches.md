## 2026-12-29: the upstream guardrails hooks have off switches

- After pulling, run `python3 scripts/upstream_guard_switches.py --apply` once on each machine that has the guardrails. `--check` must then say `has its switch` four times. pi and tc-vmh-03 haven't had it yet.
- Upstream's installer adds its plain hooks back on every run; `install-guardrails.sh` folds them in again as its last step.
- Hooks are recognised by the text of their message. If an upstream release rewords one, `tests/test_upstream_guard_switches.py` fails where the package is cloned.
