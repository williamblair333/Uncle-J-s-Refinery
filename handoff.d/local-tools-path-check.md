## 2026-12-23: file-name rules in the local-model tools

Nothing left. The rule is `_is_secret_path` in `scripts/ask_local/server.py`; the delegate server uses
the same one. Running MCP servers pick it up when their session restarts.
