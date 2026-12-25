- `scripts/gitea_pr.py merge`: refuses a PR whose head has no CI result yet. It used to merge it, so a
  merge right after a push could skip CI. Repos without workflows use `--no-ci`, as before.
