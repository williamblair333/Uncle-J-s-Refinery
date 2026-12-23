## 2026-12-23: the commit doc gate says when it can't check

`scripts/session-end-check.sh` (git's own pre-commit gate) still looks only in its own checkout's `.venv`. Without
PyYAML it already blocks, but with a Python traceback instead of a plain line.
