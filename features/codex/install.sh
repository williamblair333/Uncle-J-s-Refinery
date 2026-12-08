#!/usr/bin/env bash
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONDONTWRITEBYTECODE=1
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
