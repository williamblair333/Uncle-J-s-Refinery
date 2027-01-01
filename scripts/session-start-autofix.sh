#!/usr/bin/env bash
# session-start-autofix.sh — auto-repairs common startup failures, then shows healthcheck.
# Fires as a SessionStart hook. All operations are soft-fail (exit 0 always).
# Log: state/session-start-autofix.log

set -uo pipefail
# Derived from this script's location rather than hardcoded, so the same file works
# on Linux (/opt/proj/...) and Windows Git Bash (C:/opt/proj/...).
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG="$REPO_ROOT/state/session-start-autofix.log"

# Resolve uv explicitly: it is a declared dependency so it always exists inside the
# repo venv, whereas a bare `uv` needs the user's PATH to be set up. Prefer the
# venv copy (both layouts), fall back to PATH.
UV="$REPO_ROOT/.venv/Scripts/uv.exe"
[ -x "$UV" ] || UV="$REPO_ROOT/.venv/bin/uv"
[ -x "$UV" ] || UV="$(command -v uv 2>/dev/null || echo uv)"

ts()  { date '+%Y-%m-%d %H:%M:%S'; }
log() { printf '%s %s\n' "$(ts)" "$*" >> "$LOG" 2>/dev/null; }

# ── 0. Post-upgrade integration pending? ─────────────────────────────────────
# Flag written by async upgrade subshell (section 4 below). If the upgrade
# completed after the previous session ended, the flag will persist here.
# The post-upgrade-mcp-integration skill clears it (step 8) when done.
if [[ -f "$REPO_ROOT/state/post-upgrade-needed" ]]; then
    log "post-upgrade-needed flag found — MCP stack upgraded in a prior session, integration pending"
    printf '    NOTICE      MCP stack was upgraded in a prior session — run /post-upgrade-mcp-integration\n'
fi

# ── 1. jcodemunch staleness — compare stamp file vs git HEAD (fast, local) ───
STAMP="$REPO_ROOT/state/jcodemunch-last-indexed.sha"
CURRENT_SHA=$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || true)
INDEXED_SHA=$(cat "$STAMP" 2>/dev/null | tr -d '[:space:]' || true)

if [[ -n "$CURRENT_SHA" && "$INDEXED_SHA" != "$CURRENT_SHA" ]]; then
    log "jcodemunch stale (indexed=${INDEXED_SHA:-never} current=$CURRENT_SHA) — reindexing"
    if bash "$REPO_ROOT/scripts/jcodemunch-reindex.sh" >> "$LOG" 2>&1; then
        log "jcodemunch reindex: OK"
        printf '    AUTO-FIXED  jcodemunch reindexed\n'
    else
        log "jcodemunch reindex: FAILED"
    fi
fi

# ── 1b. origin/main regression detector ──────────────────────────────────────
# origin/main was force-reset five times before anyone noticed (see the script's
# header for why gh/branch -a both missed it). Runs synchronously and cheaply so
# the alert lands in the session banner; async would bury it in a log nobody
# reads. Soft-fail like everything else here: exit 1 means "regression found",
# not "hook broken".
REG_OUT=$(bash "$REPO_ROOT/scripts/check-origin-main-regression.sh" "$REPO_ROOT" 2>&1)
REG_RC=$?
log "origin/main check: ${REG_OUT//$'\n'/ | }"
if [[ $REG_RC -ne 0 ]]; then
    printf '%s\n' "$REG_OUT"
fi

# ── 1c. local main ahead of the remote ───────────────────────────────────────
# The 03:00 auto-maintain agent commits to local main and never pushes; the
# commits then ride into the next branch unnoticed. Shown in the banner, loudly,
# because the healthcheck tail below would cut a W line off. Detection only.
UNP_OUT=$(bash "$REPO_ROOT/scripts/check-local-main-unpushed.sh" "$REPO_ROOT" 2>/dev/null)
UNP_RC=$?
log "unpushed-main check: $UNP_OUT"
if [[ $UNP_RC -eq 1 ]]; then
    printf '    !! WARN     %s\n' "${UNP_OUT#AHEAD * }"
    printf '                Land them via branch -> PR -> merge (git log --oneline origin/main..main)\n'
fi

# ── 1c2. freeplay game session left open ────────────────────────────────────
FREEPLAY_OUT=$(bash "$REPO_ROOT/scripts/check-freeplay-session-age.sh" 2>/dev/null)
FREEPLAY_RC=$?
log "freeplay-age check: $FREEPLAY_OUT"
if [[ $FREEPLAY_RC -eq 1 ]]; then
    printf '    !! WARN     %s\n' "${FREEPLAY_OUT#OLD }"
    printf '                When the game is over: freeplay restore (freeplay status shows what it stopped)\n'
fi

# ── 1d. Heal a lockfile already merged on origin/main ──────────────────────────
LOCK_HEAL_OUT=$(timeout 40 python3 "$REPO_ROOT/scripts/uv-lock-pr.py" heal --repo "$REPO_ROOT" 2>&1)
LOCK_HEAL_RC=$?
log "uv.lock heal (exit $LOCK_HEAL_RC): ${LOCK_HEAL_OUT//$'\n'/ | }" 2>/dev/null

# ── 2. Run healthcheck once — capture output for display + stack detection ────
HEALTH_OUT=$(CHROMA_API_IMPL=chromadb.api.segment.SegmentAPI \
    bash "$REPO_ROOT/healthcheck.sh" --quick 2>&1 || true)

# ── 3. Stack packages behind HEAD — async upgrade (avoids blocking session) ───
if echo "$HEALTH_OUT" | grep -q "stack-not-at-head"; then
    log "Stack packages behind HEAD — launching async upgrade"
    (
        # Guard against concurrent upgrade runs from simultaneous session starts.
        # mkdir is atomic on every filesystem and needs no flock, which MSYS/Git
        # Bash does not ship.
        LOCK_DIR="${TMPDIR:-/tmp}/uncle-j-uv-upgrade.lock.d"
        mkdir "$LOCK_DIR" 2>/dev/null || { log "Stack upgrade already running — skipping"; exit 0; }
        trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT
        cd "$REPO_ROOT"
        if "$UV" lock --upgrade-package jcodemunch-mcp \
                      --upgrade-package jdatamunch-mcp \
                      --upgrade-package jdocmunch-mcp \
            && "$UV" sync --inexact; then
            touch "$REPO_ROOT/state/post-upgrade-needed"
            log "Stack upgrade: OK (state/post-upgrade-needed flag created)"
        else
            log "Stack upgrade: FAILED (network or resolution error)"
        fi
    ) >> "$LOG" 2>&1 &
    disown
    printf '    AUTO-FIX    MCP stack upgrading async (tail state/session-start-autofix.log)\n'
fi

guard_check_stamp="$HOME/.local/state/uj-guards/last-check"
if [[ ${UJ_GUARDS_SWITCH_DIR_TEST+x} ]]; then
    printf '%s\n' 'WARN UJ_GUARDS_SWITCH_DIR_TEST is set in a real session: guard off switches may be read from the wrong place'
fi
guard_check_pending=""
if mkdir -p -- "${guard_check_stamp%/*}"; then
    guard_check_pending=$(mktemp "${guard_check_stamp}.XXXXXX") || guard_check_pending=""
fi

for switch in "$HOME/.config/uj-guards/disabled/"* "$HOME/.config/uj-guards/disabled/".*; do
    [[ -f "$switch" ]] || continue
    name=${switch##*/}
    printf 'WARN guard %s is switched OFF (~/.config/uj-guards/disabled/%s); remove the file to turn it back on\n' "$name" "$name"
    if [[ -f "$guard_check_stamp" && "$switch" -nt "$guard_check_stamp" ]]; then
        printf 'WARN guard %s was switched OFF since the last session start (%s)\n' \
            "$name" "$(date -r "$switch" '+%Y-%m-%d %H:%M:%S %z')"
    fi
done

if [[ -n "$guard_check_pending" ]]; then
    mv -f -- "$guard_check_pending" "$guard_check_stamp" || rm -f -- "$guard_check_pending"
fi

# ── Display final healthcheck output ─────────────────────────────────────────
# Each failing check with its fix, and the result line. The last five lines, shown before, were whichever check
# runs last: a failure came with an unrelated OK, and warnings were cut off. No result line: the check broke.
printf '%s\n' "$HEALTH_OUT" | awk '
    { tail[NR % 5] = $0 }
    /^==> /          { head = $0; bad = 0; next }
    /^    X   /      { if (head != "") print head; head = ""; print substr($0, 1, 200); bad = 1; next }
    /^    W   /      { warnings++ }
    /^        fix: / { if (bad) print substr($0, 1, 200) }
    /^HEALTHCHECK: / { result = $0 }
    !/^        /     { bad = 0 }
    END {
        if (result == "") { for (i = NR + 1; i <= NR + 5; i++) if (tail[i % 5] != "") print tail[i % 5]; exit }
        if (warnings) result = result " (warnings: " warnings "; bash healthcheck.sh --quick shows them)"
        print result
    }'
exit 0
