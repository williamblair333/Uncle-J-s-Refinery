## 2026-12-25: lock drift and the nightly upgrade

- **Still open:** since 2026-12-17 the nightly upgrade runs as the agent account. It updates `uv.lock` by PR and its own venv, but not the main PC's. That venv has jcodemunch-mcp 1.108.544 while the lock has 1.108.560, and the recall bench hasn't run there since 2026-12-16. Next: a nightly step on the main PC that runs `uv sync --inexact --frozen`, re-indexes in full and runs the bench.
- Until then the healthcheck says "not as locked: jcodemunch-mcp==1.108.544 (lock has 1.108.560 ...)".
