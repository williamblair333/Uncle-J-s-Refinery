- The commit doc gate no longer switches itself off when PyYAML is missing or `.session-end.yml` can't be read or
  parsed: it blocks the commit and names the cause and the fix. A repo without that file is still allowed.
- `scripts/commit-doc-guard.sh` finds a venv from a worktree (the main checkout's) and from a session clone (the
  one jcodemunch is registered from) before it falls back to the system `python3`.
