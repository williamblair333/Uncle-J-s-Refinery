## 2026-12-30: approving from the terminal

- `just approve` needs the desk: after the merge, as `agent`, `bash scripts/regent/install-desk.sh bill/REPO N` with any open pull request. Then `just approve --check` must say `desk: running`. Until then it says that the desk isn't running.
- The desk runs from copies in agent's `~/.local/lib/regent-desk`. After a change of `desk.py`, `regent.py`, `qf_merge.py` or `gitea_pr.py`, run the installer again.
- The desk has its own copy of the checkout's git login setting (`~/.local/lib/regent-desk/gitconfig`), because agent has no login setting for its whole account. If that setting changes, run the installer again.
- The CI container has no `less`, so the change is printed there.
- Tried with a stand-in Gitea and a stand-in key, not yet with the real ones.
- Not covered: pull requests from forks and changes to protected files. The merge bot doesn't merge those, so it points to the page or to `~/qfbg`.
- Known: a program running as `bill` can post junk "approvals" through the desk. The merge bot refuses them; 20 or more after a real one would hide it, and then the web page is the way.
