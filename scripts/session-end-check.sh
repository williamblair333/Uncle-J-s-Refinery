#!/usr/bin/env bash
# session-end-check.sh — Session-end documentation gate.
#
# Usage:
#   ./session-end-check.sh              # pre-commit mode (default — blocks on missing docs)
#   ./session-end-check.sh --stop-hook  # Stop hook mode (warns via Telegram, never blocks)
#
# Reads .session-end.yml from the git root. Exits 0 (pass) when:
#   - No .session-end.yml found (repo opted out)
#   - No staged/modified files match trigger.file_types
#   - All mandatory docs or their fragments are staged or changed in the selected mode
#
# Exits 1 (block) in pre-commit mode when mandatory docs are missing from the staged diff,
# or, with a one-line reason, when the check can't run (no PyYAML, broken .session-end.yml).

set -euo pipefail

MODE="${1:-}"
PROJ_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
CONFIG_FILE="$PROJ_ROOT/.session-end.yml"

[[ -f "$CONFIG_FILE" ]] || exit 0

# ── Collect changed files ────────────────────────────────────────────────────
if [[ "$MODE" == "--stop-hook" ]]; then
    CHANGED_FILES=$(git -C "$PROJ_ROOT" diff HEAD --name-only 2>/dev/null || true)
else
    CHANGED_FILES=$(git -C "$PROJ_ROOT" diff --staged --name-only 2>/dev/null || true)
fi

[[ -n "$CHANGED_FILES" ]] || exit 0

# A python with pyyaml. A copy of this script without the helper uses python3. The Stop
# hook runs in every project, so only the commit gate may ask claude where the stack is.
PICK="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/lib/pick_python.sh"
PYTHON=python3
if [[ -f "$PICK" ]]; then
    # shellcheck source=scripts/lib/pick_python.sh
    source "$PICK"
    ASK=ask; [[ "$MODE" == "--stop-hook" ]] && ASK=""
    PYTHON="$(stack_python "$PROJ_ROOT" "$ASK")" || PYTHON=python3
fi

# ── Single Python pass: gate check + mandatory check ────────────────────────
# Passes data via env vars (same pattern as telegram-gateway-poll.sh) to avoid
# shell-quoting issues with newlines and special characters.
export SESSION_END_CONFIG="$CONFIG_FILE"
export SESSION_END_CHANGED="$CHANGED_FILES"

RESULT=$("$PYTHON" - "${BASH_SOURCE[0]}" "$PROJ_ROOT" "$MODE" <<'PY'
import os, sys
from pathlib import Path

def uncheckable(reason):
    print("UNCHECKABLE:" + reason)
    sys.exit(0)

try:
    import yaml
except ImportError:
    uncheckable(f"{sys.executable} has no PyYAML. Run install.sh in the stack checkout, "
                "or install PyYAML for that Python.")

sys.path.insert(0, str(Path(sys.argv[1]).resolve().parent))
try:
    from doc_fragments import docs_with_fragments
except ImportError:
    # A copy of this script without its sibling module (an old install, a test tree) keeps
    # the old rule: the doc itself must be staged. Fragments never loosen it by accident.
    def docs_with_fragments(*_args, **_kwargs):
        return set()

try:
    with open(os.environ["SESSION_END_CONFIG"], encoding="utf-8") as fh:
        config = yaml.safe_load(fh) or {}
    exclude_prefixes = tuple(config.get("exclude_paths") or [])
    trigger_exts = set((config.get("trigger") or {}).get("file_types") or [])
    mandatory = list(config.get("mandatory") or [])
except Exception as exc:
    uncheckable(f".session-end.yml isn't a valid policy ({type(exc).__name__}). Fix the file and try again.")
changed   = set(f.strip() for f in os.environ["SESSION_END_CHANGED"].splitlines() if f.strip())

# Exclude paths
if exclude_prefixes:
    changed = {f for f in changed if not f.startswith(exclude_prefixes)}

# File-type gate
triggered = any(
    os.path.splitext(f)[1] in trigger_exts
    for f in changed
)

if not triggered:
    print("NOT_TRIGGERED")
    sys.exit(0)

# Mandatory doc check
missing = [doc for doc in mandatory if doc not in changed]
if missing:
    covered = docs_with_fragments(sys.argv[2], missing, staged=sys.argv[3] != "--stop-hook",
                                  exclude_prefixes=exclude_prefixes)
    missing = [doc for doc in missing if doc not in covered]
if not missing:
    print("OK")
else:
    print("MISSING:" + ",".join(missing))
PY
) || RESULT="UNCHECKABLE:the check itself failed; any error is above."

if [[ "$RESULT" == UNCHECKABLE:* ]]; then
    echo "Docs not checked - ${RESULT#UNCHECKABLE:}" >&2
    exit 1  # blocks a commit; for the Stop hook it is a notice (only exit 2 blocks there)
fi
[[ "$RESULT" == "NOT_TRIGGERED" || "$RESULT" == "OK" ]] && exit 0

# ── Missing mandatory docs — act based on mode ───────────────────────────────
MISSING_LIST="${RESULT#MISSING:}"  # strip "MISSING:" prefix

if [[ "$MODE" == "--stop-hook" ]]; then
    # Stop hook: send Telegram warning (non-blocking — hook must exit 0)
    ENV_FILE="$PROJ_ROOT/.env"
    # shellcheck disable=SC1090
    [[ -f "$ENV_FILE" ]] && set -a && source "$ENV_FILE" && set +a 2>/dev/null || true

    if [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]]; then
        MSG="⚠️ Session ended with stale mandatory docs: ${MISSING_LIST/,/ • } — run session-end-checklist before next commit."
        # Dedup: skip if an identical message was sent in the last 15 s (concurrent sessions)
        DEDUP_FILE="$PROJ_ROOT/state/session-end-dedup.txt"
        MSG_HASH="$(printf '%s' "$MSG" | md5sum | cut -c1-16)"
        NOW="$(date +%s)"
        _skip=0
        if [[ -f "$DEDUP_FILE" ]]; then
            _prev_hash="$(cut -f1 "$DEDUP_FILE" 2>/dev/null)"
            _prev_ts="$(cut -f2   "$DEDUP_FILE" 2>/dev/null)"
            [[ "$_prev_hash" == "$MSG_HASH" && $(( NOW - _prev_ts )) -lt 15 ]] && _skip=1
        fi
        if [[ "$_skip" -eq 0 ]]; then
            printf '%s\t%s\n' "$MSG_HASH" "$NOW" > "$DEDUP_FILE"
            # Token as curl config on stdin, never argv (/proc/<pid>/cmdline is
            # world-readable); a malformed token can't add config lines.
            [[ "$TELEGRAM_BOT_TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] && \
            printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$TELEGRAM_BOT_TOKEN" \
              | curl -sf -X POST -K - \
                -H "Content-Type: application/json" \
                -d "{\"chat_id\":\"${TELEGRAM_CHAT_ID}\",\"text\":\"$MSG\"}" \
                >/dev/null 2>&1 || true
        fi
    fi
    exit 0

else
    # Pre-commit: block with actionable error
    echo ""
    echo "❌ Session-end checklist: mandatory docs not staged"
    echo ""
    echo "  Missing:"
    IFS=',' read -ra DOCS <<< "$MISSING_LIST"
    for doc in "${DOCS[@]}"; do
        echo "    • $doc"
    done
    echo ""
    echo "  Add a fragment (changelog.d/<date>-<topic>.md, handoff.d/<date>-<topic>.md) or stage the doc."
    echo "  To skip: git commit --no-verify  (use sparingly)"
    echo ""
    exit 1
fi
