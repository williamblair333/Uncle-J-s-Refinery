#!/usr/bin/env bash
# Stop hook — a run file that logs to william-run.log needs a watch armed before it is handed over.
# Also block raw sudo commands and requests for William to paste output.
# Resolve the installed symlink to find the Python script in the repo.
HERE="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
python3 "$HERE/../../scripts/handoff_watch_check.py" 2>/dev/null || exit 0
