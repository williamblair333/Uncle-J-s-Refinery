#!/usr/bin/env bash
# PreToolUse(Bash) hook: doc gate for `git commit` in this repo. All logic lives in
# commit_doc_guard.py (see its docstring for what it gates and why); this wrapper
# only picks an interpreter that has pyyaml: this checkout's venv, the main checkout's
# (from a worktree), the venv jcodemunch is registered from (from a session clone), then
# python3. Fails open: no python, no block.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INPUT="$(cat)"
PY=""
use_venv() {
    local py
    [ -n "$1" ] || return 1
    for py in "$1/.venv/Scripts/python.exe" "$1/.venv/bin/python"; do
        [ -x "$py" ] && PY="$py" && return 0
    done
    return 1
}
main_checkout() {
    local git_dir
    git_dir="$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" && dirname "$git_dir"
}
registered_stack() {  # takes over a second, so only when a commit may be in the command
    [[ "$INPUT" == *commit* ]] || return 0
    timeout 10 claude mcp get jcodemunch 2>/dev/null </dev/null |
        grep -oE '/[^ ]+/\.venv/bin/jcodemunch-mcp' | head -1 | sed 's|/\.venv/.*||'
}
use_venv "$ROOT" || use_venv "$(main_checkout)" || use_venv "$(registered_stack)" ||
    PY="$(command -v python3 2>/dev/null)"
[ -n "$PY" ] || exit 0
exec "$PY" "$ROOT/scripts/commit_doc_guard.py" <<<"$INPUT"
