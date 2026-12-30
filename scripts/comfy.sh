#!/usr/bin/env bash
# `just comfy <compose args>` for docker/comfyui/compose.yaml.
# `up` goes through dcup when it's installed, so port 8188 is claimed in the Docker port
# registry; every other subcommand (down, logs, build, ps, …) is plain `docker compose`.
set -euo pipefail

PROJ_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE="$PROJ_ROOT/docker/comfyui/compose.yaml"
OUTPUTS="${COMFY_OUTPUTS:-/opt/outputs/comfyui}"

DCUP="$(command -v dcup || true)"
DCUP_FALLBACK="${DCUP_FALLBACK:-/opt/lib/docker-port-registry/dcup}"
[[ -n "$DCUP" || ! -x "$DCUP_FALLBACK" ]] || DCUP="$DCUP_FALLBACK"

# A freeplay game session freed the GPU on purpose; an image job (make_image, the chat page's
# /image) would otherwise load ComfyUI onto the card mid-game. Same check as heretic.sh.
case "${1:-}" in
    up|start|restart|build)
        if [[ -z "${FREEPLAY_IGNORE:-}" ]] && command -v freeplay >/dev/null \
                && freeplay active 2>/dev/null; then
            echo "comfy: a game session is open (freeplay status); not starting ComfyUI." >&2
            echo "  When the game is over: freeplay restore. To start it anyway: FREEPLAY_IGNORE=1" >&2
            exit 1
        fi
        ;;
esac

if [[ "${1:-}" == up ]]; then
    # Docker would create a missing bind source as root; make it as the user first.
    mkdir -p "$OUTPUTS"
    if [[ -n "$DCUP" ]]; then
        shift
        exec "$DCUP" up -f "$COMPOSE" "$@"
    fi
fi
exec docker compose -f "$COMPOSE" "$@"
