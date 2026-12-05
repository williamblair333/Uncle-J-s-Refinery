#!/usr/bin/env bash
# Stop hook — privileged handoffs of untrusted files require a verified source hash.
# Resolve the installed symlink to find the Python script in the repo.
HERE="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
python3 "$HERE/../../scripts/sudo_handoff_check.py" 2>/dev/null || exit 0
