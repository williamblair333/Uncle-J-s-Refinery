#!/usr/bin/env bash
# Post-install sanity check for the Claude retrieval stack (Linux/macOS).

set -u
STACK_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_BIN="$STACK_ROOT/.venv/bin"

# Ensure ~/.local/bin (where uv, uvx, and the Claude CLI typically land) is
# visible in this process. Without
# this, a just-installed stack fails verification until the user opens a new
# shell — which contradicts the one-shot-install goal in the PRD.
case ":$PATH:" in
    *":$HOME/.local/bin:"*) : ;;
    *) export PATH="$HOME/.local/bin:$PATH" ;;
esac

fails=0
pass() { printf '  \033[32mPASS\033[0m  %s\n' "$1"; }
fail() { printf '  \033[31mFAIL\033[0m  %s -- %s\n' "$1" "$2"; fails=$((fails+1)); }
warn() { printf '  \033[33mWARN\033[0m  %s -- %s\n' "$1" "$2"; }
check() {
    local name="$1"; shift
    if "$@" >/dev/null 2>&1; then pass "$name"; else fail "$name" "exit $?"; fi
}

agy_bin() {
    if [ "${AGY_BIN+x}" = x ]; then
        case "$AGY_BIN" in
            */*) [ -f "$AGY_BIN" ] && [ -x "$AGY_BIN" ] ;;
            ?*) command -v -- "$AGY_BIN" >/dev/null ;;
            *) return 1 ;;
        esac
    else
        command -v agy >/dev/null ||
            { [ -f "$HOME/.local/bin/agy" ] && [ -x "$HOME/.local/bin/agy" ]; }
    fi
}

# Check the user-scope setup installed by install.sh and install-reliability.sh.
delegate_offload_enabled() {
    local config_dir="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
    jq -e '.mcpServers.delegate != null' "${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json" >/dev/null 2>&1 &&
        jq -e '
            .disableAllHooks != true and any(.hooks.PreToolUse[]?.hooks[]?;
                (.command // "") | test("(offload-check|self-work-budget)\\.sh"))
        ' "$config_dir/settings.json" >/dev/null 2>&1
}

printf '\n\033[36mVerifying Claude retrieval stack at %s\033[0m\n\n' "$STACK_ROOT"

echo "Python stack (venv binaries):"
check "jcodemunch-mcp --version" "$VENV_BIN/jcodemunch-mcp" --version
check "jdatamunch-mcp --help"    "$VENV_BIN/jdatamunch-mcp" --help
check "jdocmunch-mcp --help"     "$VENV_BIN/jdocmunch-mcp"  --help

echo
echo "External helpers:"
check "uv available"     uv  --version
check "uvx available"    uvx --version
check "node available"   node --version
check "npx available"    npx  --version
check "git available"    git  --version
check "claude CLI"       claude --version
if agy_bin; then
    pass "agy (Antigravity CLI)"
else
    agy_help='not found: ask_agy calls will fail. Install it and run `just agy-login`'
    if delegate_offload_enabled; then
        fail "agy (Antigravity CLI)" "$agy_help"
    else
        warn "agy (Antigravity CLI)" "$agy_help, or ignore if this host does not use Gemini"
    fi
fi

echo
echo "uvx-managed servers (may download on first run):"
check "serena --help (via uvx)"          uvx --from git+https://github.com/oraios/serena serena --help
check "mcp-server-motherduck --help"     uvx mcp-server-motherduck --help

# Installer sets web_dashboard_open_on_launch: false in ~/.serena/serena_config.yml
# so Serena doesn't spawn a new browser tab on every Claude Code session start.
check "serena dashboard auto-open disabled" bash -c 'grep -qE "^[[:space:]]*web_dashboard_open_on_launch:[[:space:]]*false" "$HOME/.serena/serena_config.yml"'

echo
echo "Node server (Context7):"
check "@upstash/context7-mcp resolvable" npx --yes "@upstash/context7-mcp" --help

echo
# Source dreaming env if present (set by features/dreaming/install.sh)
[ -f "$STACK_ROOT/state/dreaming.env" ] && source "$STACK_ROOT/state/dreaming.env"

echo "Dreaming feature (when DREAMING_ENABLED=1):"
if [ "${DREAMING_ENABLED:-0}" = "1" ]; then
    check "dreaming cron installed" bash -c 'crontab -l 2>/dev/null | grep -q uncle-j-dreaming'
    check "dream.sh executable" test -x "$STACK_ROOT/features/dreaming/dream.sh"
    check "dream-synthesizer skill installed" test -d "$HOME/.claude/skills/dream-synthesizer"
else
    printf '  SKIP  dreaming checks (DREAMING_ENABLED not set)\n'
fi

echo
echo "Global skills (installed by install-reliability.sh):"
for _skill in outcomes orchestrator per-task-review-cycle post-upgrade-mcp-integration; do
    check "skill: $_skill" test -f "$HOME/.claude/skills/$_skill/SKILL.md"
done

echo
echo "Session stats feature:"
check "stats.sh present and executable" test -x "$STACK_ROOT/features/session-stats/stats.sh"
check "stats.sh --dry-run exits 0" bash "$STACK_ROOT/features/session-stats/stats.sh" --dry-run
check "/stats command installed" test -f "$HOME/.claude/commands/stats.md"
check "session-stats cron installed" bash -c 'crontab -l 2>/dev/null | grep -q uncle-j-session-stats'

echo
if [ "$fails" -eq 0 ]; then
    printf '\033[32mAll checks passed.\033[0m\n'
    exit 0
else
    printf '\033[31m%d check(s) failed.\033[0m\n' "$fails"
    exit 1
fi
