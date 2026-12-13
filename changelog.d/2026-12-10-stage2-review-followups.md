- **Changed:** Both QF Stage 2 review jobs check for the base judge after extraction and print all findings,
  expert notes, and applicable design sections from the review result JSON in the job log.
- **Changed:** `config/gitea-no-ci-repos.txt` no longer lists `bill/qf-voice`: its main now requires the two QF review checks, so `gitea_pr` waits for them.
