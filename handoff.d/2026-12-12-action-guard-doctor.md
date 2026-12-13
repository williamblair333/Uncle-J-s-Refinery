## 2026-12-12 — Action guard in install and doctor

Section 5b3 and the doctor's `action-guard` check share `scripts/action_guard_install.py`.
A regular file at the link path or unreadable settings require manual review.
`tests/test_doctor_action_guard.py` covers lost registrations, conflicts and installer warnings.
- Review fix (manager, #685): from a linked worktree both installers report `worktree` and change nothing, and the doctor prints INFO instead of offering a migration, so `--fix` can never repoint the global hook into a removable worktree. Tests set UJ_GUARD_INSTALL_ALLOW_WORKTREE=1 (test-only). Checked live from this worktree 12-12.
