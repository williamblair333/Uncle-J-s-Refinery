## 2026-12-18 — qf_merge: empty required set merges (2A); real-Gitea fixes

- 2A is in qf_merge.py. ~/qfmc pins the old qf_merge.py hash, so the manager rebuilds ~/qfmc at this merge before William's next apply.
- Before `qfmc enable-timer`: the manager sweeps open PRs in the 35 governed repos and retitles held ones `[hold]`. About 30 repos that never auto-merged now will.
- The real-Gitea test found 2 bugs the fake API hid: a 403 on /branch_protections for write-only qf-merger, and null statuses.
- Verified on 28.4.0: a push moves PR updated_at (test_push_moves_pr_updated_at_on_real_gitea).
