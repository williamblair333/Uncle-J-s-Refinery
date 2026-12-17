- `~/qfmc` is built with `python3 scripts/qf_merge/make_qfmc.py > ~/qfmc` from a clean detached worktree at the merged
  commit; the wrapper re-checks HEAD, cleanliness and six file hashes before running qfmc.py.
- Red at the test commit (make_qfmc.py absent); green next commit.
- Runbook names make_qfmc.py (open gate).
