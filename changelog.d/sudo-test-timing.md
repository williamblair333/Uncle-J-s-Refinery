## 2026-12-25

- **Fixed:** `tests/test_qfx3_sudoers.py` could fail on a busy machine: its fake terminal typed the second password before sudo asked for it. It now answers each prompt once.
