- qf-merger bootstrap: `scripts/qf_merge/make_qfmc.py` builds `~/qfmc`, which now refuses to run unless the checkout HEAD is
  the pinned commit, `git status --ignored` is empty, and all six installed files match their sha256 (qfmc.py, qf_merge.py,
  both units, both config files). README: the Gitea URL is this host's own address, so no plaintext warning.
- Red at the test commit (make_qfmc.py absent); green next commit.
- Runbook names make_qfmc.py (open gate).
- Round 2 (agy review): unique placeholders, show-toplevel and skip-worktree/assume-unchanged refusals, per-file refusal tests, README no-truncate build and repo-list change procedure.
- Green after the round-2 fix commit.
