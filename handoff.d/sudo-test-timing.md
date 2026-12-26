## 2026-12-25: the sudo test no longer fails under load

- The driver took a late line break for the same password prompt again and used up the next answer. The bug was in the test, not in `sudoers_edit.py`. A new test without Docker sends the line break late on purpose.
