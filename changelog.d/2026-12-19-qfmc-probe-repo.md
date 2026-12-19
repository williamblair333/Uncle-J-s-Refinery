- qfmc probe moved to `bill/qfmc-probe` (private, Actions off, main's rule copies qf-canary main's protected files).
  Cause of the 405 "Not all required status checks successful" on the canary (PRs 25, 26): Gitea 28.4.0 applies
  the repo owner's and the instance's REQUIRED SCOPED WORKFLOWS to every PR, whatever the branch rule says
  (IsPullCommitStatusPass → EffectiveRequiredContexts), and qf-canary's owner has them. qf-merger is a collaborator on
  the probe repo only while a probe runs (removed with a readback, also on failure); rollback deletes the repo. A pass
  still needs Gitea's exact "Changed protected files". New `bash ~/qfmc probe-and-enable`: probe then enable-timer
  in one session (one password, one login code, one cleanup code). After a failed probe or enable, Remaining lists
  only what that run changed and says the install is intact. The repo is created through the admin route (the session
  token lacks write:user), and qf-merger joins the whitelist only while it has access (28.4.0 drops it otherwise).
  tests/test_qfmc_real_gitea.py reproduces the canary 405 on the real image by seeding an owner-scoped required workflow.
- Review fixes: a half-failed probe access grant is removed too; a null whitelist after removal no longer fails a clean pass.
- tests: the real-Gitea scoped-workflow seeding waits for the sqlite lock.
