## 2026-12-26

- Docs search also matches by meaning, not only by words. `pyproject.toml` installs jdocmunch with its `fastembed` extra, whose model (all-MiniLM-L6-v2, 87 MB, downloaded once) runs on this machine. On 29 natural questions the right page came up 19 times instead of 12. The nightly re-index still keeps the local-only projects without embeddings.
- `httpx2`, `httpcore2` and `truststore` are in `uv.lock` now, so `config/venv-extras.txt` no longer lists them.
