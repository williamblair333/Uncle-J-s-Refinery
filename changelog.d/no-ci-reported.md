## 2026-12-28

- `scripts/gitea_pr.py`: for a commit with no checks, `merge`, `merge-when-ready` and `wait-ci` say
  "no CI reported". Gitea answers "pending" there, which read as a CI run that never finished.
  Exit codes and merge rules are the same.
