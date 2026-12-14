## 2026-12-14 — push-guard: a branch ending in "-main" is not main (QF q92)

- `hooks/discipline/push-guard.sh` judges each ref by its destination (the part after a refspec's `:`). The last
  `/` component must be exactly main, master or production. Before, any non-word character counted as a
  separator, so pushing or deleting `qf/q91-prepush-origin-main` was blocked as a "direct push to main". The same
  rule now applies to the current-branch check for a bare `git push`.
- Still blocked, and pinned by tests: `main`, `MAIN`, `HEAD:main`, `+HEAD:refs/heads/main`, `:main`,
  `--delete main`, `-d production`, `refs/heads/main` and `-f origin main`.
