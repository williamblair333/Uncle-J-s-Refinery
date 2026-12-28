## 2026-12-28: "no CI reported" is not "pending"

- `gitea_pr.py` says "no CI reported" when a commit has zero statuses (a repo without workflows, or
  CI that hasn't started). "pending" now always means a check exists and hasn't finished.
