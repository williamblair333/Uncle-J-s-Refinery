- `healthcheck.sh` recognises a worker account: jcodemunch is registered from another checkout's venv and the
  account has no `uncle-j-auto-maintain` job. Things that are missing there (crons, memory index, Ollama and so on)
  are listed as "not set up on this worker account" instead of failing. Stale or broken things still fail (q196).
- PORTING says `judge` runs when the user types `/judge`.
