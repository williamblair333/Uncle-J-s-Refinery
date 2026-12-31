## 2026-12-31 — One touch for every pull request that waits

- `just approvals` lists the pull requests that wait for William in all governed projects. `just approvals --touch` approves
  what that list showed, each at the commit he saw, with one touch of his key; `--skip 2,3` leaves some out.
- The merge bot (`scripts/qf_merge/regent.py`) accepts a signed list of up to 20 pull requests besides the single form.
- The desk names the open pull requests, and says which are approved already.
- `just approve` refuses a pull request that doesn't go into the project's default branch: the bot never merges those.
- The real-Gitea merge tests wait until Gitea's "mergeable" stays true; it takes the first one back while it checks.
