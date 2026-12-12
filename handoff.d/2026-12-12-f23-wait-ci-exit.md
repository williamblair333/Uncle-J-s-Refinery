## 2026-12-12 — QF f23: wait-ci exit code

- `wait-ci` exits 0 only on `success`. No script in the repo chains on it; only the manager's merge jobs do,
  and since 14:31 they re-read the status themselves until this lands.
- Checked: `tests/test_gitea_pr.py` 210 pass. The new parametrized test failed for failure/error/warning before
  the fix.
