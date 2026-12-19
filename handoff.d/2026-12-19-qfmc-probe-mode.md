- 2026-12-19 qfmc split: `bash ~/qfmc` (apply) leaves the merge timer off. Next runs: `bash ~/qfmc probe`
  (needs bill's password; a pass writes /var/lib/ci-qfgate/merge/probe.json), then `bash ~/qfmc enable-timer`.
  The manager rebuilds ~/qfmc at the merge commit. If the probe fails again with "Not all required status
  checks", read Gitea's server log for that minute before changing code. Tests: tests/test_qfmc.py (unit),
  tests/test_qfmc_real_gitea.py::test_probe_mode_then_enable_timer_on_real_gitea (real 28.4.0).
