## 2026-12-12 — qf-approve snapshot: approved means CI-checked (QF 3.5)

- `scripts/qf_approver/snapshot.py` + `approve.py snapshot FIGURE`: seals a figure into the repo's
  approved/FIGURE/SHA12/ only if its last PR is merged, both QF statuses on the PR head are success and made by
  Actions (empty creator + this repo's actions-run URL), and the figure's tree is unchanged since. The folder is
  made with mkdir (never replaced), files with O_EXCL, sealed 0444/0555; a partial run removes its own folder.
- Invention-guard roots now include anatomy-lab's approved/ (and the worktree globs) for every figure. Real-payload
  tests show qf-send and qf-approve still run from a lab session.
