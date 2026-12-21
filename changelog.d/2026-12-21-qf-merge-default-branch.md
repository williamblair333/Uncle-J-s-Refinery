## 2026-12-21 — merge bot: any default branch, and a line for stuck PRs (q172)

- The bot merges into each repo's default branch, whatever it's called. Before, it silently skipped gitea-infra
  (trunk), M2TWEOP-library (master) and skillforge (skillforge-v04).
- It does so only where qfmc has set up and verified that branch. qfmc writes the list to `branches.json`, and leaves
  out a branch other than `main` whose rule is missing or has no protected files.
- An open PR that has been mergeable and green for 3 days without merging gets one line a day in `merge.log`, with the
  reason. Drafts and held PRs don't.
- Takes effect at the next `bash ~/qfmc`.
