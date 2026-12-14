#!/usr/bin/env bash
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONDONTWRITEBYTECODE=1
if [[ -z "${CODEX_HOME:-}" ]]; then
    export CODEX_HOME="$HOME/.codex"
    echo "codex-install: CODEX_HOME not set, using $CODEX_HOME"
fi
case "${1:-}" in
    --uninstall)
        python3 "$here/install_policy.py" --uninstall
        python3 "$here/install_hooks.py" --uninstall
        python3 "$here/install_mcp.py" --uninstall
        ;;
    *)
        python3 "$here/install_mcp.py" "$@"
        python3 "$here/install_hooks.py"
        python3 "$here/install_policy.py"
        ;;
esac
