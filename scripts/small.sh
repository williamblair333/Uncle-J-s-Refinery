#!/usr/bin/env bash
# `just small <compose args>` for docker/llama-small/compose.yaml (CPU model for the Pi / tc-vmh-03).
# `up` goes through dcup when it's installed, so its port is claimed in the Docker port
# registry; every other subcommand (down, logs, ps, …) is plain `docker compose`.
# A host-only docker/llama-small/compose.override.yaml (its own model or llama.cpp build,
# kept out of git with .git/info/exclude) is added when it exists, the way plain
# `docker compose` would; naming -f explicitly otherwise skips it.
set -euo pipefail

PROJ_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIR="${SMALL_COMPOSE_DIR:-$PROJ_ROOT/docker/llama-small}"
FILES=(-f "$DIR/compose.yaml")
[[ -f "$DIR/compose.override.yaml" ]] && FILES+=(-f "$DIR/compose.override.yaml")

DCUP="$(command -v dcup || true)"
DCUP_FALLBACK="${DCUP_FALLBACK:-/opt/lib/docker-port-registry/dcup}"
[[ -n "$DCUP" || ! -x "$DCUP_FALLBACK" ]] || DCUP="$DCUP_FALLBACK"

if [[ "${1:-}" == up && -n "$DCUP" ]]; then
    shift
    # Files before `up`: dcup rejects a second -f after it ("unknown shorthand flag").
    exec "$DCUP" "${FILES[@]}" up "$@"
fi
exec docker compose "${FILES[@]}" "$@"
