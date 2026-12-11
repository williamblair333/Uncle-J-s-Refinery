#!/usr/bin/env bash
# `just heretic <compose args>` for docker/llama-heretic/compose.yaml.
# `up` goes through dcup when it's installed, so port 8090 is claimed in the Docker port
# registry (the chat page's Start and ask-local-up.sh do the same); every other
# subcommand (down, logs, ps, …) is plain `docker compose`.
set -euo pipefail

PROJ_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE="$PROJ_ROOT/docker/llama-heretic/compose.yaml"

# `just gpu mtw2` writes state/gpu-mode; every `up` honours it (scripts/gpu-mode.sh)
if [[ "$(cat "$PROJ_ROOT/state/gpu-mode" 2>/dev/null)" == mtw2 ]]; then
    export HERETIC_FIT="${HERETIC_FIT:-1024}" HERETIC_CTX="${HERETIC_CTX:-65536}" HERETIC_NP="${HERETIC_NP:-2}"
fi

DCUP="$(command -v dcup || true)"
DCUP_FALLBACK="${DCUP_FALLBACK:-/opt/lib/docker-port-registry/dcup}"
[[ -n "$DCUP" || ! -x "$DCUP_FALLBACK" ]] || DCUP="$DCUP_FALLBACK"

case "${1:-}" in
    up|start|restart)
        # A freeplay game session freed the GPU on purpose; an on-demand start (ask_local,
        # local-claude, gpu-mode) would load 9 GB back onto the card mid-game.
        if [[ -z "${FREEPLAY_IGNORE:-}" ]] && command -v freeplay >/dev/null \
                && freeplay active 2>/dev/null; then
            echo "heretic: a game session is open (freeplay status); not starting Heretic." >&2
            echo "  When the game is over: freeplay restore. To start it anyway: FREEPLAY_IGNORE=1" >&2
            exit 1
        fi
        if [[ "$1" == up && -n "$DCUP" ]]; then
            shift
            exec python3 "$PROJ_ROOT/scripts/render_gpu.py" start "$DCUP" up -f "$COMPOSE" "$@"
        fi
        exec python3 "$PROJ_ROOT/scripts/render_gpu.py" start docker compose -f "$COMPOSE" "$@"
        ;;
    down)
        # During a game session, stop and keep the container: freeplay journaled it and its
        # restore only runs `docker start`, so a removed container can't come back
        # (2026-12-09: "No such container: llama-heretic"). FREEPLAY_IGNORE=1 removes it.
        if [[ -z "${FREEPLAY_IGNORE:-}" ]] && command -v freeplay >/dev/null \
                && freeplay active 2>/dev/null; then
            shift
            echo "heretic: a game session is open; stopping Heretic but keeping its container" \
                "so freeplay restore can start it. To remove it anyway: FREEPLAY_IGNORE=1" >&2
            exec docker compose -f "$COMPOSE" stop "$@"
        fi
        ;;
esac
exec docker compose -f "$COMPOSE" "$@"
