#!/usr/bin/env bash
# `just local-claude [claude args]` — Claude Code on the local Heretic model, with every
# hook, skill, MCP server and CLAUDE.md rule in place. For when Claude's usage runs out.
#
#   just local-claude                 interactive session in the current directory
#   just local-claude -p "prompt"     one-shot
#   just local-claude check           smoke test: one -p turn must answer (run after Claude Code updates)
#   just local-claude proxy           start the shim proxy only
#   just local-claude stop            stop the shim proxy
#
# Heretic needs a single 128k slot: the first request from this repo is ~37k tokens
# (CLAUDE.md, MEMORY.md, hook context, tool schemas). When Heretic runs with less, this
# restarts it at LOCAL_CLAUDE_CTX, but only while it is idle. In mtw2 GPU mode it keeps
# 2 slots and grows each to LOCAL_CLAUDE_CTX.
# Docs: docs/LOCAL-CLAUDE.md.
set -euo pipefail

PROJ_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HERETIC="${LOCAL_CLAUDE_UPSTREAM:-http://127.0.0.1:8090}"
PORT="${LOCAL_CLAUDE_PORT:-8094}"
CTX="${LOCAL_CLAUDE_CTX:-131072}"
PROXY_LOG="$PROJ_ROOT/state/local-claude-proxy.log"

die() { echo "local-claude: $*" >&2; exit 1; }

slot_ctx() {  # smallest per-slot context Heretic serves, or empty if it is down
    curl -s -m5 "$HERETIC/slots" 2>/dev/null \
        | python3 -c 'import sys,json; s=json.load(sys.stdin); print(min(x["n_ctx"] for x in s))' 2>/dev/null || true
}

heretic_idle() {  # true only when a probe answers and every slot is idle; a failed probe is "busy"
    curl -s -m5 "$HERETIC/slots" 2>/dev/null \
        | python3 -c 'import sys,json; s=json.load(sys.stdin); sys.exit(0 if s and not any(x.get("is_processing") for x in s) else 1)' \
        2>/dev/null
}

wait_heretic() {  # until the slot is big enough: the old container may still answer at first
    local have=""
    for _ in $(seq 1 60); do
        have="$(slot_ctx)"
        [[ -n "$have" && "$have" -ge "$CTX" ]] && return 0
        sleep 3
    done
    die "Heretic did not come up with a ${CTX}-token slot on $HERETIC (last seen: ${have:-down}; just heretic logs)"
}

ensure_heretic() {
    local have
    have="$(slot_ctx)"
    if [[ -n "$have" && "$have" -ge "$CTX" ]]; then
        return 0
    fi
    # mtw2 mode keeps its 2 slots (one stays free for ask_local) and its full-GPU fit; each
    # slot grows to CTX. That costs ask_local speed under CPU load (11-30: 21 s -> 56-83 s
    # for a 7k-token summary), so the way back to 2 x 32k is printed below.
    local np=1
    [[ "$(cat "$PROJ_ROOT/state/gpu-mode" 2>/dev/null)" == mtw2 ]] && np=2
    if [[ -n "$have" ]] && ! heretic_idle; then
        die "Heretic is busy (or didn't answer) at ${have} ctx. Retry when it's idle, or run: HERETIC_CTX=$((CTX * np)) HERETIC_NP=$np just heretic up -d"
    fi
    echo "local-claude: starting Heretic with ${np} x ${CTX}-token slots (was ${have:-down})." >&2
    echo "local-claude: afterwards, 'just heretic up -d --force-recreate' restores the faster default slots." >&2
    HERETIC_CTX="$((CTX * np))" HERETIC_NP="$np" "$PROJ_ROOT/scripts/heretic.sh" up -d >&2
    wait_heretic
}

proxy_health() { curl -s -m3 "http://127.0.0.1:$PORT/local-claude/health" 2>/dev/null; }
proxy_up() { proxy_health | grep -q '"ok": true'; }

ensure_proxy() {
    if proxy_up; then
        local up
        up="$(proxy_health | python3 -c 'import sys,json; print(json.load(sys.stdin).get("upstream",""))' 2>/dev/null)"
        [[ "$up" == "${HERETIC%/}" ]] && return 0
        die "the proxy on :$PORT forwards to $up, not $HERETIC. Run 'just local-claude stop' first."
    fi
    mkdir -p "$PROJ_ROOT/state"
    nohup python3 "$PROJ_ROOT/scripts/local-claude/proxy.py" --port "$PORT" --upstream "$HERETIC" \
        >>"$PROXY_LOG" 2>&1 &
    for _ in $(seq 1 20); do
        proxy_up && return 0
        sleep 0.5
    done
    die "proxy did not start on 127.0.0.1:$PORT (see $PROXY_LOG)"
}

# Claude Code's attribution header changes every request and throws away llama.cpp's
# prompt cache (up to 90% slower). It only honours the switch from a settings file, not
# the shell, so pass one with --settings (merged over ~/.claude/settings.json; hooks stay).
SETTINGS="$PROJ_ROOT/state/local-claude-settings.json"
# The approval gate (docs/approval-gate.md) blocks here, not just audits: Heretic is the
# model that acted on a room-only "approval" (parity, 12-08). LOCAL_CLAUDE_APPROVAL_GATE=audit
# logs instead; =off leaves it out.
GATE_MODE="${LOCAL_CLAUDE_APPROVAL_GATE:-enforce}"
write_settings() {
    mkdir -p "$PROJ_ROOT/state"
    GATE_MODE="$GATE_MODE" GATE="$PROJ_ROOT/hooks/guardrails/approval-gate.py" python3 -c '
import json, os, shlex
s = {"env": {"CLAUDE_CODE_ATTRIBUTION_HEADER": "0"}}
mode = os.environ["GATE_MODE"]
if mode != "off":
    cmd = "APPROVAL_GATE_MODE=" + shlex.quote(mode) + " python3 " + shlex.quote(os.environ["GATE"])
    s["hooks"] = {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": cmd}]}]}
print(json.dumps(s))' >"$SETTINGS"
}

# API_TIMEOUT_MS (12-16): Heretic reads a ~32k-token opening prompt at ~30 tok/s, about
# 9-18 minutes. Claude Code's default wait gave up first and resent the request, so Heretic
# restarted the read and never answered (proxy log: client_gone every 5-10 min). One hour.
run_claude() {
    write_settings
    ANTHROPIC_BASE_URL="http://127.0.0.1:$PORT" \
    ANTHROPIC_AUTH_TOKEN=local \
    ANTHROPIC_API_KEY='' \
    ANTHROPIC_MODEL=heretic \
    ANTHROPIC_SMALL_FAST_MODEL=heretic \
    ANTHROPIC_DEFAULT_HAIKU_MODEL=heretic \
    ANTHROPIC_DEFAULT_SONNET_MODEL=heretic \
    ANTHROPIC_DEFAULT_OPUS_MODEL=heretic \
    CLAUDE_CODE_SUBAGENT_MODEL=heretic \
    CLAUDE_CODE_AUTO_COMPACT_WINDOW="$CTX" \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    API_TIMEOUT_MS="${API_TIMEOUT_MS:-3600000}" \
    UNCLE_J_LOCAL_CLAUDE=1 \
        "$@"
}

case "${1:-}" in
    stop)
        if pkill -f "scripts/local-claude/proxy.py --port $PORT( |$)"; then echo "proxy on :$PORT stopped"
        else echo "no proxy running on :$PORT"; fi
        ;;
    proxy)
        ensure_heretic; ensure_proxy
        echo "proxy up: 127.0.0.1:$PORT -> $HERETIC (${CTX} ctx)"
        ;;
    check)
        ensure_heretic; ensure_proxy
        tmp="$(mktemp -d)"
        trap 'rm -rf "$tmp"' EXIT
        echo "local-claude check: one headless turn on Heretic (first turn prefills ~15-60 s)..."
        out="$(cd "$tmp" && run_claude timeout 900 claude --settings "$SETTINGS" -p --max-turns 2 --output-format json \
            "Reply with exactly the word PONG and nothing else." 2>/dev/null || true)"
        if result="$(printf '%s' "$out" | python3 "$PROJ_ROOT/scripts/local-claude/proxy.py" --parse-result)" \
            && [[ "$result" =~ ^[[:space:]\"\'\`*]*PONG[[:punct:]]*\ \( ]]; then  # the answer itself, not "I cannot say PONG"
            echo "PASS: $result"
        else
            echo "FAIL: $result" >&2
            echo "  proxy log: $PROJ_ROOT/state/local-claude.jsonl   heretic: just heretic logs" >&2
            exit 1
        fi
        ;;
    *)
        ensure_heretic; ensure_proxy
        run_claude exec claude --settings "$SETTINGS" "$@"
        ;;
esac
