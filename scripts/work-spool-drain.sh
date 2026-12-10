#!/usr/bin/env bash
# Run from the agent user's timer. The service supplies its own environment.
set -euo pipefail
[[ -v TG_WORK_SPOOL_DIR ]] || exit 0
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PROJ_ROOT="${PROJ_ROOT:-$(cd "$script_dir/.." && pwd)}"
exec /usr/bin/python3 -I -B "$script_dir/lib/work_spool.py"
