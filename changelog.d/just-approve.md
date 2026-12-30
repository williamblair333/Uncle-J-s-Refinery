## 2026-12-30

- **Added:** `just approve REPO NUMBER` shows a pull request and approves it with one touch of the security key, with no session and no browser. It also works for pull requests from other people. When a touch can't get it merged, it says why and what to do. `d` shows the whole change in `less`, or prints it where `less` isn't installed. `--dry-run` only shows it; `--check` says if the keys and the desk are there.
- **Added:** `scripts/regent/desk.py`, a small service in agent's account that shows a pull request and posts signed approvals, with its installer `scripts/regent/install-desk.sh` (`--undo` removes it). The installer tries the Gitea login the way the service will use it, before it installs anything.
