## 2026-12-07 — Wire the floor gate driver into governed CI

Call run_all.py from the trusted workflow with the base branch config and lockfile, the reviewed PR checkout and commit IDs, and the workflow start timestamp. Provide GITEA_TOKEN in the job environment for waiver approval checks. The summary shows each gate's result and whether a validated waiver covers a failure.
