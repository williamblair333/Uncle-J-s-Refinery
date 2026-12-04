# shellcheck shell=bash
# claude_text: headless Claude for jobs that only turn text into text (analysis, synthesis).
# Source this file, then:   answer=$(claude_text < prompt.txt)
#
# The prompt comes on stdin, never on argv (ps shows argv; long prompts hit ARG_MAX; no @-file mentions, which need
# file access). What the call gets, and why:
#   --tools ""                  no built-in tools at all: no shell, no file reads or writes, no web
#   --strict-mcp-config         no MCP servers (none is passed with --mcp-config)
#   --setting-sources ""        no user/project settings, so no hooks and no permission allow-lists apply
#   --no-session-persistence    nothing saved to ~/.claude/projects
#   a fresh empty cwd           no project CLAUDE.md or .mcp.json is picked up
# Used by scripts/stack-alerts-send.sh and features/dreaming/dream.sh (both were full-access: user MCP loaded, and
# dream.sh ran with --dangerously-skip-permissions). Needs only the Claude login.
#
# --setting-sources "" also drops a model pinned in user settings: set CLAUDE_TEXT_MODEL to pin one here instead.
claude_text() {
  local bin="${CLAUDE_BIN:-claude}" dir rc=0 model=()
  # Resolve to an absolute path BEFORE the cd below, so a relative CLAUDE_BIN keeps working.
  bin="$(command -v "$bin" 2>/dev/null)" || { echo "claude_text: no claude binary (${CLAUDE_BIN:-claude})" >&2; return 127; }
  [ -n "${CLAUDE_TEXT_MODEL:-}" ] && model=(--model "$CLAUDE_TEXT_MODEL")
  dir="$(mktemp -d "${TMPDIR:-/tmp}/claude-text.XXXXXX")" || { echo "claude_text: mktemp failed" >&2; return 1; }
  ( cd "$dir" && "$bin" --print --tools "" --strict-mcp-config --setting-sources "" --no-session-persistence "${model[@]}" ) || rc=$?
  rmdir "$dir" 2>/dev/null || true
  return "$rc"
}
