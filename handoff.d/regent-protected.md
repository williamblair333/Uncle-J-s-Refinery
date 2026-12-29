## 2026-12-29: no wasted touches

- autark #260 got a touch that couldn't merge it, because it adds a workflow file. `sign.py` now needs `--checkout FOLDER` and refuses such a PR.
- The list of protected folders is a constant in `sign.py`. The real rule is in Gitea, where only an admin can read it.
