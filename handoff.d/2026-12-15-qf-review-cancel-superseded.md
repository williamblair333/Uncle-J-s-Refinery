- q109 qf-review concurrency (worktree Uncle-J-s-Refinery-q109): merges by break-glass (docs/quality-framework). Then
  re-copy the template verbatim into each gated repo's `.gitea/workflows/qf-review.yml` (qf-voice first, as a separate
  break-glass PR); that PR's own run is the canary that Gitea evaluates the group expression.
