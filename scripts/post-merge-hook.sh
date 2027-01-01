#!/usr/bin/env bash
# git post-merge hook: detect what changed in a pull and alert the user.
# Installed by install.sh as .git/hooks/post-merge.
# Safe to re-run; exits 0 always (hook failures must not block the merge).
set -uo pipefail

PROJ_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="$PROJ_ROOT/.env"
LOG="$PROJ_ROOT/state/post-merge.log"

mkdir -p "$PROJ_ROOT/state"
log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG"; }

# A merge in a linked worktree (git worktree add) runs this same hook, but PROJ_ROOT is always the main
# checkout. So a worktree's merge used to re-index the shared jcodemunch/jdocmunch indexes and re-run the
# installers from the main checkout, against changes the main checkout doesn't have (2026-12-05: the docs
# index's head was a worktree merge commit, and 622 of 3000 sampled sections didn't match the files).
# Only a clear "this git dir isn't the common one" skips; if git can't answer, the hook runs as before.
# QF_POSTMERGE_FORCE=1 runs it anyway.
if [[ "${QF_POSTMERGE_FORCE:-0}" != 1 ]]; then
  git_dir=$(git rev-parse --absolute-git-dir 2>/dev/null) || git_dir=""
  common_dir=$(git rev-parse --git-common-dir 2>/dev/null) || common_dir=""
  [[ -n "$common_dir" ]] && common_dir=$(cd "$common_dir" 2>/dev/null && pwd -P) || common_dir=""
  [[ -n "$git_dir" ]] && git_dir=$(cd "$git_dir" 2>/dev/null && pwd -P) || git_dir=""
  if [[ -n "$git_dir" && -n "$common_dir" && "$git_dir" != "$common_dir" ]]; then
    log "post-merge: merge in linked worktree $(pwd), skipped (re-index, installers and alerts run only for the main checkout)"
    exit 0
  fi
fi

[[ -f "$ENV_FILE" ]] && set -a && source "$ENV_FILE" && set +a

# ------------------------------------------------------------------
# Collect changed files since last pull
# ------------------------------------------------------------------
CHANGED=$(git diff ORIG_HEAD HEAD --name-only 2>/dev/null) || CHANGED=""
if [[ -z "$CHANGED" ]]; then
  log "post-merge: no file changes detected, skipping."
  exit 0
fi

log "post-merge: pull landed, analyzing changes..."

# Public mirror (QF q87): push only main and tags to GitHub, in the background so the hook never waits on
# the network. Fast-forward only; it logs to state/public-mirror.log and alerts on a refusal.
if [[ -f "$PROJ_ROOT/scripts/public_mirror_push.sh" ]]; then
  ( timeout 300 bash "$PROJ_ROOT/scripts/public_mirror_push.sh" >> "$PROJ_ROOT/state/public-mirror.log" 2>&1 & )
  log "post-merge: public mirror push started in the background (state/public-mirror.log)"
fi

# ------------------------------------------------------------------
# Categorize changes into action items
# ------------------------------------------------------------------
ACTIONS=()

# New feature install scripts that weren't present before
while IFS= read -r f; do
  if [[ "$f" =~ ^features/([^/]+)/install\.sh$ ]]; then
    feature="${BASH_REMATCH[1]}"
    # Only flag if this file was ADDED (not modified)
    if git diff ORIG_HEAD HEAD --diff-filter=A --name-only 2>/dev/null | grep -qF "$f"; then
      ACTIONS+=("🆕 New feature: <b>${feature}</b> — run: bash features/${feature}/install.sh")
    fi
  fi
done <<< "$CHANGED"

# install.sh itself changed
if echo "$CHANGED" | grep -qE "^install\.sh$"; then
  ACTIONS+=("🔧 <b>install.sh</b> updated — re-run ./install.sh to apply new setup steps")
fi

# CLAUDE.md routing policy changed
if echo "$CHANGED" | grep -qE "^CLAUDE\.md$"; then
  ACTIONS+=("📋 <b>CLAUDE.md</b> updated — copy to ~/.claude/CLAUDE.md if you use global routing")
fi

# verify.sh changed — new checks may catch config drift
if echo "$CHANGED" | grep -qE "^verify\.sh$"; then
  ACTIONS+=("✅ <b>verify.sh</b> updated — run ./verify.sh to check for new requirements")
fi

# healthcheck.sh changed — re-run to pick up fixes or new probes
if echo "$CHANGED" | grep -qE "^healthcheck\.sh$"; then
  ACTIONS+=("🩺 <b>healthcheck.sh</b> updated — run bash ./healthcheck.sh to see current state")
fi

# New scripts
NEW_SCRIPTS=$(git diff ORIG_HEAD HEAD --diff-filter=A --name-only 2>/dev/null \
  | grep -E "^scripts/[^/]+\.sh$" \
  | sed 's|scripts/||' || true)
if [[ -n "$NEW_SCRIPTS" ]]; then
  NAMES=$(echo "$NEW_SCRIPTS" | tr '\n' ' ')
  ACTIONS+=("📜 New scripts: ${NAMES}— check scripts/ for wiring instructions")
fi

# ------------------------------------------------------------------
# Auto-run install-reliability.sh when skill tree or installer changed
# (silent — no user action needed; logged to post-merge.log)
# Fires before the ACTIONS early-exit so it runs even on skill-only pulls.
# ------------------------------------------------------------------
if echo "$CHANGED" | grep -qE '^(global-skills/|install-reliability\.sh)'; then
    INSTALL_REL="$PROJ_ROOT/install-reliability.sh"
    if [[ -x "$INSTALL_REL" ]]; then
        log "post-merge: skill tree changed — running install-reliability.sh..."
        bash "$INSTALL_REL" >> "$LOG" 2>&1 && \
            log "post-merge: install-reliability.sh complete" || \
            log "post-merge: install-reliability.sh failed (non-fatal)"
    fi
fi

# ------------------------------------------------------------------
# Auto re-index jdocmunch / jcodemunch. Silent (logged to post-merge.log).
# These MUST run before the "nothing actionable" early exit below: ACTIONS only
# holds things a human has to do, and a pull that changed nothing but, say,
# scripts/auto-maintain.sh produces no ACTIONS. They used to sit after that exit,
# so such a merge logged "maintenance/docs only" and left the index stale.
# ------------------------------------------------------------------
# Docs index: after every pull too, for the same reason as the code index below. jdocmunch exits 0 when it
# fails, so the nightly job's function runs it: that one reads "success" in the answer.
JDOCMUNCH="$PROJ_ROOT/.venv/bin/jdocmunch-mcp"
DOCS_LIB="$PROJ_ROOT/scripts/lib/jdocmunch-index-local.sh"
if [[ -x "$JDOCMUNCH" && -f "$DOCS_LIB" ]]; then
    PY="$PROJ_ROOT/.venv/bin/python"
    [[ -x "$PY" ]] || PY=python3
    is_local_only() { return 1; }   # this repo is public; the lib asks for every root
    # shellcheck source=lib/jdocmunch-index-local.sh
    source "$DOCS_LIB"
    log "post-merge: re-indexing jdocmunch docs..."
    if run_index_local "$PROJ_ROOT" "$(basename "$PROJ_ROOT")"; then
        log "post-merge: jdocmunch re-index complete"
    else
        log "post-merge: jdocmunch re-index failed (non-fatal)"
    fi
elif [[ -x "$JDOCMUNCH" ]]; then
    log "post-merge: $DOCS_LIB is missing — docs index left stale"
fi

# Code index: after every pull, docs-only ones too. The health check compares the index's commit stamp with
# HEAD, so skipping these made it report a stale index that wasn't (2026-12-27). Incremental, about 4 s.
REINDEX="$PROJ_ROOT/scripts/jcodemunch-reindex.sh"
if [[ -f "$REINDEX" ]]; then
    log "post-merge: re-indexing jcodemunch..."
    bash "$REINDEX" >> "$LOG" 2>&1 && \
        log "post-merge: jcodemunch re-index complete" || \
        log "post-merge: jcodemunch re-index failed (non-fatal)"
else
    log "post-merge: $REINDEX is missing — index left stale"
fi

# ------------------------------------------------------------------
# Nothing actionable (for a human — re-indexing above already ran)
# ------------------------------------------------------------------
if [[ ${#ACTIONS[@]} -eq 0 ]]; then
  log "post-merge: no actionable changes (maintenance/docs only)."
  exit 0
fi

# ------------------------------------------------------------------
# Build message
# ------------------------------------------------------------------
N=${#ACTIONS[@]}
HEADER="⚙️ Uncle J's Refinery pull — ${N} item$([ $N -gt 1 ] && echo s) need$([ $N -eq 1 ] && echo s || echo '') attention:"
BODY=""
for action in "${ACTIONS[@]}"; do
  BODY+="• ${action}"$'\n'
done
BODY+=$'\n'"<code>cd $PROJ_ROOT && ./verify.sh</code> to check current state."

FULL_MSG="${HEADER}"$'\n\n'"${BODY}"

log "post-merge actions:"
for action in "${ACTIONS[@]}"; do log "  $action"; done

# ------------------------------------------------------------------
# Deliver: Telegram if configured, terminal otherwise
# ------------------------------------------------------------------
if [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]]; then
  source "$PROJ_ROOT/lib/notify.sh"
  notify_send_text "$FULL_MSG" && log "post-merge: Telegram alert sent." || \
    log "post-merge: Telegram send failed — see above."
else
  echo ""
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
  # Strip HTML tags for terminal output
  echo "$FULL_MSG" | sed 's/<[^>]*>//g'
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
  echo ""
fi

exit 0
