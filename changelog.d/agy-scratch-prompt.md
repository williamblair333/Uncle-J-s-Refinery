## 2026-12-25

- **Fixed:** agy jobs that may edit were told to save scripts in the scratch folder, where the guard refuses them, so a good job came back as failed. They now use `/tmp`, like read-only jobs.
- **Fixed:** `uv run` inside an agy job no longer leaves a `.venv` in a repo that has none. An empty one blocked every commit there.
- **Fixed:** the same goes for a worktree inside a checkout that has a `.venv`.
