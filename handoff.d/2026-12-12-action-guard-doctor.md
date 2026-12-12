## 2026-12-12 — Action guard in install and doctor

Section 5b3 and the doctor's `action-guard` check share `scripts/action_guard_install.py`.
A regular file at the link path or unreadable settings require manual review.
`tests/test_doctor_action_guard.py` covers lost registrations, conflicts and installer warnings.
