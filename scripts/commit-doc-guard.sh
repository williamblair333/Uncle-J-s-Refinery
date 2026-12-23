#!/usr/bin/env bash
# PreToolUse(Bash) hook: doc gate for `git commit` in this repo. All logic lives in
# commit_doc_guard.py (see its docstring for what it gates and why); this wrapper
# only picks an interpreter that has pyyaml (scripts/lib/pick_python.sh says where it
# looks). Fails open: no python, no block.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INPUT="$(cat)"
# shellcheck source=scripts/lib/pick_python.sh
source "$ROOT/scripts/lib/pick_python.sh" 2>/dev/null || stack_python() { command -v python3; }
ASK=""
[[ "$INPUT" == *commit* ]] && ASK=ask  # the slow lookup only when a commit may be in the command
PY="$(stack_python "$ROOT" "$ASK")"
[ -n "$PY" ] || exit 0
exec "$PY" "$ROOT/scripts/commit_doc_guard.py" <<<"$INPUT"
