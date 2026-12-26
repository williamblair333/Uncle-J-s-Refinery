## 2026-12-26

- Langfuse SDK locked in the group `tracing`. The first nightly sync after the merge changes about 15 packages in the main PC's venv. `langfuse` 3 needs `packaging` below 26, so the whole lock stays at 25.
- `turbovec`, `httpx2`, `httpcore2` and `truststore` are unused leftovers in that venv, listed in `config/venv-extras.txt`. Uninstall them, then delete their lines.
