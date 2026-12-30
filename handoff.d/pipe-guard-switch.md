## 2026-12-29: pipe-to-shell-guard has an off switch

- Every hook now has one, so the kill-switch standard is done. On a machine that already has the guard, run `python3 scripts/hooks_fail_closed.py --apply` once after pulling; `--check` must then say `pipe-to-shell-guard: 1 entries, 1 fail-closed`.
- Not run on the other machines yet: pi and tc-vmh-03 need the `--apply` line after their next pull.
- `--check` exits 1 on a machine that still has only upstream's inline rule. `bash scripts/repoint-pipe-guard.sh` fixes that.
