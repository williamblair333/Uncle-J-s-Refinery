## 2026-12-28

- New `scripts/qf_merge/regent.py`: checks a PR approval signed with William's security key. It counts for one
  repository, PR, head commit and base branch, for at most a day, and only if the key was touched. A later request for changes cancels it. Nothing uses it yet.
