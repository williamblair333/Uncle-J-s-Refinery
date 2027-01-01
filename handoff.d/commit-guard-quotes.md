## 2027-01-01 — commit guard and nested quotes

- Found by reading 30 days of live hook refusals. The refused command of 2026-12-25 23:34 is a test case now.
- Each `$(...)` is read as a command of its own. Blanking the quotes, the first try, let
  `GIT_AUTHOR_NAME="A B" git commit --no-verify` through; the cases that showed it are tests now.
