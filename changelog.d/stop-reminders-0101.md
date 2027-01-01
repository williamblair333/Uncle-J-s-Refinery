## 2027-01-01: fewer repeated lines when a session stops

- **Added:** `refinery-doctor.sh --check pr-check-hook --fix` takes a leftover Stop hook, `pr-check.sh`, out of `~/.claude/settings.json`. No installer writes it. It asked for `gh pr create` 1,260 times in 30 days, also where the repo is on Gitea.
- **Changed:** `unpushed-warn.sh` warns once per session and commit. It repeated the same line at every stop: 622 times in 30 days for about 132 different states. It waits at most two seconds for its input.
- **Changed:** the doctor's two checks that remove a hook share one function.
- **Added:** `tests/test_hooks_have_evidence.py` fails when a hook script has no measured result named in `STANDARDS.md`. With that, the standard behaviour-bench-per-hook is done.
