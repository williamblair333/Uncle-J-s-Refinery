#!/usr/bin/env bash
# sync_memory.sh — export Claude transcripts to markdown and index them into the
# memweave memory store. This is the single seam the freshness cron and the
# Stop-hook both call.
#
# The Obsidian vault mirror was removed 2026-11-22: the vault had gone stale (last
# real edit 08-22), and its old priorities came back from searches looking current.
# Decisions now live in each repo's HANDOFF/ROADMAP and Claude's memory notes.
#
# Idempotent: export overwrites each per-session markdown file; memweave's index()
# re-embeds only changed files (SHA-256 hash compare), so re-running is cheap and
# resumes a partial load.
#
# A mkdir lock guards the single-writer sqlite index against concurrent runs (cron +
# Stop-hook firing together) — without it, two index() passes would race and could
# corrupt the store. The lock records its holder's PID so a killed run's lock is
# reclaimed instead of blocking every later sync (see the lock block below).
#
# Logging: writes progress to stdout and errors to stderr. Each caller owns its log
# destination — the nightly cron and the Stop-hook both redirect to
# state/memweave-sync.log; a manual run prints to the terminal. (Not self-teeing
# avoids double-logged lines when a caller also redirects to that file.)
#
# Usage:
#   scripts/memweave/sync_memory.sh [PROJECT|--all] [LIMIT]
#     --all    export EVERY project under ~/.claude/projects (cross-project corpus) — the
#              nightly cron uses this; the store ~/.uncle-j-memory becomes the global store
#     PROJECT  single project dir name under ~/.claude/projects (default: this project) — the
#              session-end Stop-hook uses this for a fast incremental ingest
#     LIMIT    optional: only the N most recent transcripts per project (default: all)
set -euo pipefail

# Derived from this script's location rather than hardcoded, so the same file works
# on Linux (/opt/proj/...) and Windows Git Bash (C:/opt/proj/...).
REPO="${QF_MEMWEAVE_SYNC_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
if grep -qxF "uncle-j-memweave-sync" "$REPO/state/disabled-features" 2>/dev/null; then
  printf 'switched off by state/disabled-features (%s)\n' "uncle-j-memweave-sync"
  exit 0
fi
# Resolve both venv layouts: Windows puts the interpreter in Scripts/, POSIX in bin/.
VENV="$REPO/.venv-memweave/Scripts/python.exe"
[ -x "$VENV" ] || VENV="$REPO/.venv-memweave/bin/python"
MODE="${1:-}"
LIMIT="${2:-}"
LOCK="${TMPDIR:-/tmp}/memweave-sync.lock"

mkdir -p "$REPO/state"

# Defence in depth, not the fix. Every call site in export_transcripts.py and
# mw_search.py now names its encoding explicitly, which is what actually makes
# this correct. These two say the same thing at the process level so that any
# print() or open() added later — by us or by the memweave library, which
# index_workspace.py calls and we do not control — cannot silently fall back to
# cp1252 under Task Scheduler, where no console codepage is inherited.
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

# Tell "memweave was never installed for this account" apart from "its venv has gone".
# The worker account (agent) has neither venv nor store, and this script runs from its Stop
# hook on every single turn end: before 2026-12-28 that printed one ERROR line and exited 1
# each time, so the session showed "Stop hook failed: exited with code 1" all day for a
# feature that account does not have. No store and no venv is nothing to do, not a failure.
# A store WITHOUT a venv is the real fault: transcripts are already indexed there and the
# sync that keeps them current cannot run.
STORE="${MEMWEAVE_WORKSPACE:-$HOME/.uncle-j-memory}"
if [ ! -x "$VENV" ]; then
  if [ ! -d "$STORE" ]; then
    echo "[$(date -Iseconds)] sync skipped — memweave is not installed for this account (no venv at $VENV, no store at $STORE)"
    exit 0
  fi
  echo "[$(date -Iseconds)] sync ERROR — memweave venv missing at $VENV (the store $STORE exists, so its index is going stale)" >&2
  exit 1
fi

# Serialize: a concurrent sync (cron vs Stop-hook) must not race the sqlite index.
# mkdir is atomic on every filesystem and needs no flock, which MSYS/Git Bash
# does not ship.
#
# The EXIT trap never runs when the holder is SIGKILLed, and a lock left that way
# used to skip every later sync silently — 26 skips on 2026-10-04 before anyone
# looked. So the holder writes its PID, and a later run reclaims the lock when:
#   - the recorded PID is gone, or
#   - there is no PID file and the lock is over a minute old (a live holder only
#     sits between mkdir and the write for microseconds), or
#   - the lock is over two hours old whatever its PID, because PIDs get reused.
#     The longest real sync in 544 logged runs took 199 s.
# Reclaim renames the lock aside rather than deleting it: rename is atomic, so of
# two runs racing to reclaim the same dead lock only one wins. The winner then
# checks it moved the lock it judged (same PID); if a racer had already replaced
# it with a live one, it puts that back and skips.
LOCK_MAX_AGE_MIN=120
lock_pid() { cat "$1/pid" 2>/dev/null || true; }
lock_is_stale() {
  local pid
  pid="$(lock_pid "$LOCK.d")"
  if [ -n "$(find "$LOCK.d" -maxdepth 0 -mmin +"$LOCK_MAX_AGE_MIN" 2>/dev/null)" ]; then
    return 0
  elif [ -n "$pid" ]; then
    ! kill -0 "$pid" 2>/dev/null
  else
    [ -n "$(find "$LOCK.d" -maxdepth 0 -mmin +1 2>/dev/null)" ]
  fi
}
if ! mkdir "$LOCK.d" 2>/dev/null; then
  if [ -d "$LOCK.d" ] && lock_is_stale; then
    judged_pid="$(lock_pid "$LOCK.d")"
    aside="$LOCK.d.stale.$$"
    if mv "$LOCK.d" "$aside" 2>/dev/null; then
      if [ "$(lock_pid "$aside")" = "$judged_pid" ]; then
        echo "[$(date -Iseconds)] reclaimed stale lock $LOCK.d (holder pid '${judged_pid}' gone or lock over ${LOCK_MAX_AGE_MIN} min old)"
        rm -rf "$aside"
      else
        mv "$aside" "$LOCK.d" 2>/dev/null || true
      fi
    fi
  fi
  if ! mkdir "$LOCK.d" 2>/dev/null; then
    echo "[$(date -Iseconds)] sync skipped — another sync holds $LOCK.d (pid '$(lock_pid "$LOCK.d")')"
    exit 0
  fi
fi
echo "$$" > "$LOCK.d/pid"
# Release only a lock this run still owns: past the age cap another run may have
# reclaimed it, and deleting theirs would let a third run in alongside them.
trap '[ "$(lock_pid "$LOCK.d")" = "$$" ] && { rm -f "$LOCK.d/pid"; rmdir "$LOCK.d" 2>/dev/null; }; true' EXIT

if [ "$MODE" = "--all" ]; then
  export_args=(--all-projects)
  scope="all-projects"
else
  # MODE empty (Stop-hook passes '') falls back to this project.
  # Claude names each transcript dir after the project path with ':' '/' '\' → '-'
  # (Linux /opt/proj/X → -opt-proj-X; Windows C:\opt\proj\X → C--opt-proj-X), so
  # derive the slug instead of hardcoding the Linux form.
  #
  # The slug must be built from the NATIVE path: under MSYS $REPO is the mounted
  # form (/c/opt/proj/X), which would yield "-c-opt-proj-X" instead of the
  # "C--opt-proj-X" Claude actually uses. cygpath -w recovers the Windows form.
  REPO_NATIVE="$REPO"
  if command -v cygpath >/dev/null 2>&1; then
    REPO_NATIVE="$(cygpath -w "$REPO" 2>/dev/null || printf '%s' "$REPO")"
  fi
  REPO_SLUG="$(printf '%s' "$REPO_NATIVE" | tr ':\\/' '---')"
  PROJECT="${MODE:-$REPO_SLUG}"
  export_args=(--project="$PROJECT")
  scope="project=$PROJECT"

  # No session has run in this project yet — nothing to export. Exit clean rather
  # than letting export_transcripts.py raise FileNotFoundError into the Stop hook.
  if [ ! -d "$HOME/.claude/projects/$PROJECT" ]; then
    echo "[$(date -Iseconds)] sync skipped — no transcripts yet for $PROJECT"
    exit 0
  fi
fi
[ -n "$LIMIT" ] && export_args+=(--limit "$LIMIT")

echo "===== [$(date -Iseconds)] memweave sync: $scope limit=${LIMIT:-all} ====="

# export_transcripts.py now exits non-zero when any single transcript failed,
# while still exporting all the others. Under `set -e` that would abort the run
# here and skip indexing entirely — so one bad transcript would keep every good
# one that was just written out of the index, which is the opposite of why the
# per-file handler exists. Capture the status, index regardless, and carry the
# failure to the exit code so the run still reports itself unsuccessful.
export_rc=0
"$VENV" "$REPO/scripts/memweave/export_transcripts.py" "${export_args[@]}" || export_rc=$?

# Second source, nightly (--all) only: daily summaries of the Telegram chat, written
# by the local model (scripts/lib/tg_history.py; summaries only, never raw turns).
# Needs the stack venv (httpx), not the memweave one. Non-fatal: a down or slow local
# model leaves the day unsummarized and the next night retries it. This runs inside
# the sync lock, so it's bounded: at most 2 days a run, 120 s per model call (~4 min
# worst case; a Stop-hook sync that arrives meanwhile just skips, as it does today).
if [ "$MODE" = "--all" ] && [ -x "$REPO/.venv/bin/python" ]; then
  ASK_LOCAL_TIMEOUT=120 "$REPO/.venv/bin/python" "$REPO/scripts/lib/tg_history.py" summarize --max-days 2 \
    || echo "[$(date -Iseconds)] WARN telegram summaries incomplete (local model down or slow?) — retried next run" >&2
fi

"$VENV" "$REPO/scripts/memweave/index_workspace.py"
echo "===== [$(date -Iseconds)] sync complete ====="

if [ "$export_rc" -ne 0 ]; then
  echo "[$(date -Iseconds)] sync FAILED — export reported errors above (rc=$export_rc);" \
       "the documents that did export were still indexed" >&2
  exit "$export_rc"
fi
