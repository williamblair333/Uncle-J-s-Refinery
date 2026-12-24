- `scripts/session-end-check.sh` finds a Python with PyYAML the same way as the commit doc gate, through one shared
  helper (`scripts/lib/pick_python.sh`). When it can't check the docs it says why in one line, not a traceback.
