# shellcheck shell=bash
# Sourced by the doc gates (commit-doc-guard.sh, session-end-check.sh), which need PyYAML.

_venv_python() {
    local py
    [ -n "$1" ] || return 1
    for py in "$1/.venv/Scripts/python.exe" "$1/.venv/bin/python" "$1/.venv/bin/python3"; do
        [ -x "$py" ] && printf '%s\n' "$py" && return 0
    done
    return 1
}

# stack_python CHECKOUT [ask] prints the python to use: the checkout's own venv, the main
# checkout's (from a worktree), with "ask" the venv jcodemunch is registered from (from a
# session clone), then python3. Asking claude takes over a second, so callers opt in and it
# is skipped when python3 already has PyYAML. Fails when there is no python at all.
stack_python() {
    local git_dir stack
    _venv_python "$1" && return 0
    git_dir="$(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" &&
        _venv_python "$(dirname "$git_dir")" && return 0
    if [ "${2:-}" = ask ] && ! python3 -c 'import yaml' >/dev/null 2>&1 </dev/null; then
        stack="$(timeout 10 claude mcp get jcodemunch 2>/dev/null </dev/null |
            grep -oE '/[^ ]+/\.venv/bin/jcodemunch-mcp' | head -1 | sed 's|/\.venv/.*||')" || stack=""
        _venv_python "$stack" && return 0
    fi
    command -v python3
}
