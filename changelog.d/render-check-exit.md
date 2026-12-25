## 2026-12-24: the README render check no longer passes when it couldn't check

- **Fixed:** `global-skills/writing-docs/render_check.py` always exited 0, even when Gitea answered 401. It now exits 1 when something doesn't render or an image is missing, and 2 when the page wasn't checked, with a line that says why.
