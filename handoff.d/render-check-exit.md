## 2026-12-24: the README render check no longer passes when it couldn't check

- `render_check.py` exits 2 for "not checked". On dma64 `bill` has no Gitea login, so it exits 2 there until someone with a login runs it.
