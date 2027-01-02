#!/usr/bin/env bash
# healthcheck.sh — runtime invariants check for Uncle J's Refinery.
#
# Complements verify.sh (install-time binary checks) by verifying
# everything is actually wired up and responding. Catches the silent
# regressions that install-time checks miss:
#   - jcodemunch registered at local scope (masks the venv path)
#   - langfuse wiped from .venv by a uv sync (Stop hook dies silently)
#   - docker stack crashed overnight
#   - MCP_TIMEOUT or Langfuse env reset
#   - secrets committed to the working tree
#
# Usage:
#   ./healthcheck.sh            # --quick (default; <5s; safe for SessionStart)
#   ./healthcheck.sh --quick
#   ./healthcheck.sh --full     # adds end-to-end smoke test (~30s; nested claude -p)
#
# Exit: 0 if all checks pass, 1 if any check fails.
# Final stdout line is machine-parseable:
#   HEALTHCHECK: ok
#   HEALTHCHECK: fail (<count>) -- <first failing check>

set -uo pipefail
# Deliberately NOT using -e: a failed check must not abort the rest.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$REPO_ROOT/lib/nvidia.sh"
MODE="quick"
FIX_ALL=false
for arg in "$@"; do
    case "$arg" in
        --quick)  MODE="quick" ;;
        --full)   MODE="full"  ;;
        --fixall) FIX_ALL=true ;;
        -h|--help)
            sed -n '1,18p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *) echo "Unknown arg: $arg" >&2; exit 2 ;;
    esac
done

# Platform. Several invariants below are Linux-shaped (cron, systemd) and have a
# different implementation or none at all on Windows. Asserting them unchanged
# reports a working install as broken, which is how a Windows host showed 7
# failures while every component it actually has was healthy.
case "$(uname -s 2>/dev/null || echo unknown)" in
    MINGW*|MSYS*|CYGWIN*) PLATFORM="windows" ;;
    Darwin)               PLATFORM="macos"   ;;
    *)                    PLATFORM="linux"   ;;
esac

step() { printf '\n==> %s\n' "$*" >&2; }
ok()   { printf '    OK  %s\n' "$*" >&2; }
warn() { printf '    W   %s\n' "$*" >&2; }
bad()  { printf '    X   %s\n' "$*" >&2; }
# Not applicable on this platform — reported, but never counted as a failure.
na()   { printf '    --  %s\n' "$*" >&2; }
# Worker account: jcodemunch is registered from another checkout's venv and this account has no
# auto-maintain job, so install.sh and its crons never ran here. check_jcodemunch_path sets this
# to that checkout. Call not_here only where something is MISSING; broken must still fail, and so must
# stale, except the docs index: no job here refreshes it, so check_docmunch_indexed warns instead.
WORKER_STACK=""
not_here() {
    [ -n "${WORKER_STACK:-}" ] && na "$1: not set up on this worker account (the stack is $WORKER_STACK)"
}
hint() {
    printf '        fix: %s\n' "$*" >&2
    # When hint is a runnable command: auto-run under --fixall, or offer [y/N] interactively.
    if [[ "$*" == run:\ * ]]; then
        local cmd="${*#run: }"
        cmd="${cmd%  (*}"   # strip trailing parenthetical notes like "  (or re-run X)"
        if [[ "${FIX_ALL:-false}" == true ]]; then
            printf '        Auto-fixing: %s\n' "$cmd" >&2
            bash -c "$cmd" || printf '        Command exited non-zero — check output above\n' >&2
        elif [[ -t 2 ]]; then
            printf '        Fix it now? [y/N] ' >&2
            local reply=""
            read -r reply </dev/tty 2>/dev/null || true
            if [[ "$reply" =~ ^[Yy]$ ]]; then
                printf '        Running: %s\n' "$cmd" >&2
                bash -c "$cmd" || printf '        Command exited non-zero — check output above\n' >&2
            fi
        fi
    fi
}

# A feature can be deliberately not installed on a host — the Windows port omits
# dreaming and session-stats. Without this, an intentional omission is reported
# forever as a failure, which is indistinguishable from a broken install. One
# feature name per line in state/disabled-features (gitignored, per-host).
feature_disabled() {
    local f="$REPO_ROOT/state/disabled-features"
    [ -f "$f" ] && grep -qxF "$1" "$f"
}

# Dreaming state: "off" (disabled-features has `dreaming` or dreaming.env sets
# DREAMING_ENABLED=0), "not-set-up" (dreaming.env missing and not off), or "on".
# install.sh checks only for "not-set-up": no env file and no disabled-features
# entry. DREAMING_ENABLED can only distinguish "off" from "on" when the file exists.
dreaming_state() {
    local df="$REPO_ROOT/state/disabled-features"
    local envf="$REPO_ROOT/state/dreaming.env"
    if [ -f "$df" ] && grep -qxF "dreaming" "$df"; then
        echo "off"
        return 0
    fi
    if [ ! -f "$envf" ]; then
        echo "not-set-up"
        return 0
    fi
    local enabled
    enabled="$(grep -E '^[[:space:]]*(export[[:space:]]+)?DREAMING_ENABLED=' "$envf" 2>/dev/null | tail -n 1 | sed -E "s/^[[:space:]]*(export[[:space:]]+)?DREAMING_ENABLED=//; s/[[:space:]]*#.*$//; s/^[\"']//; s/[\"']$//; s/^[[:space:]]*//; s/[[:space:]]*$//" || true)"
    if [ "$enabled" = "0" ]; then
        echo "off"
    else
        echo "on"
    fi
}

if [ -r "$REPO_ROOT/state/disabled-features" ]; then
    _disabled_list=""
    while IFS= read -r _line || [ -n "$_line" ]; do
        _line="${_line#"${_line%%[![:space:]]*}"}"
        _line="${_line%"${_line##*[![:space:]]}"}"
        [ -n "$_line" ] || continue
        _disabled_list="${_disabled_list:+$_disabled_list, }$_line"
    done < "$REPO_ROOT/state/disabled-features"
    if [ -n "$_disabled_list" ]; then
        na "switched off on this host: $_disabled_list"
    fi
    unset _disabled_list _line
fi

# Scheduled jobs. Linux registers them with cron; Windows has no cron daemon and
# uses Task Scheduler under the same job names. One accessor so the checks below
# do not care which is in use.
scheduled_jobs() {
    if [ "$PLATFORM" = "windows" ]; then
        # MSYS rewrites any argument that looks like a POSIX path, so a bare
        # /query reaches schtasks as C:/util/apps/Git/query and it exits with a
        # usage error. Suppressing that conversion is the difference between
        # reading the real task list and silently reporting every job missing.
        MSYS2_ARG_CONV_EXCL='*' schtasks /query /fo list 2>/dev/null || true
    else
        crontab -l 2>/dev/null || true
    fi
}

checks_failed=0
first_fail=""
record_fail() {
    checks_failed=$((checks_failed + 1))
    [ -z "$first_fail" ] && first_fail="$1"
}

# ----- 1. verify.sh passes --------------------------------------------------
check_verify() {
    step "verify.sh — install-time binaries"
    if "$REPO_ROOT/verify.sh" >/dev/null 2>&1; then
        ok "verify.sh all PASS"
    else
        bad "verify.sh reported failures"
        hint "run: $REPO_ROOT/verify.sh   # then re-run whichever install step failed"
        record_fail "verify.sh"
    fi
}

# ----- 2. all 6 stack MCP servers connected ---------------------------------
check_mcp_connected() {
    step "MCP servers — configured stack servers connected"
    local output
    output="$(claude mcp list 2>&1)" || {
        bad "claude mcp list failed"
        hint "run: claude --version   # then: $REPO_ROOT/install.sh --auto-register"
        record_fail "mcp-list"
        return
    }
    # `claude mcp list` only lists CONFIGURED servers, so a server that was never
    # registered on this host is indistinguishable from one that is down if we
    # assert a fixed list of six. Split the difference: the jMunch trio is the
    # core stack and must be present and Connected; duckdb/serena/context7 are
    # supplementary (duckdb+serena need uvx, context7 needs Node) and are only
    # asserted when this host actually registered them.
    local missing=() unconfigured=() pending=()
    for name in jcodemunch jdatamunch jdocmunch; do
        if ! printf '%s\n' "$output" | grep -qE "^${name}: .*[✓✔] Connected"; then
            missing+=("$name")
        fi
    done
    # A newly added .mcp.json server sits in "Pending approval" until a human
    # approves it once. That is a distinct state from down: nothing is broken and
    # no re-registration helps, so counting it as a failure sends the reader at
    # the wrong fix (--auto-register cannot approve anything).
    for name in duckdb serena context7; do
        if ! printf '%s\n' "$output" | grep -qE "^${name}:"; then
            unconfigured+=("$name")
        elif printf '%s\n' "$output" | grep -qE "^${name}: .*Pending approval"; then
            pending+=("$name")
        elif ! printf '%s\n' "$output" | grep -qE "^${name}: .*[✓✔] Connected"; then
            missing+=("$name")
        fi
    done
    [ ${#unconfigured[@]} -gt 0 ] && na "not registered on this host: ${unconfigured[*]} (supplementary — core jMunch trio is what the routing policy depends on)"
    if [ ${#pending[@]} -gt 0 ]; then
        warn "awaiting one-time approval: ${pending[*]}"
        hint "run \`claude\` and approve the project .mcp.json servers (one time; --auto-register does not apply)"
    fi
    # duckdb launches via uvx (mcp-server-motherduck); its first MCP handshake at
    # session-open can outrun a single probe on a cold machine. It cold-starts in
    # <1s once the uvx cache is warm, so poll up to ~15s before declaring failure:
    # a genuine down state still surfaces, only the cold-start race is absorbed.
    if [[ ${#missing[@]} -eq 1 && "${missing[0]}" == "duckdb" ]]; then
        local i
        for i in 1 2 3 4 5; do
            sleep 3
            output="$(claude mcp list 2>&1)"
            if printf '%s\n' "$output" | grep -qE "^duckdb: .*[✓✔] Connected"; then
                ok "all configured stack servers Connected (duckdb warmed after ${i} retr$([ "$i" -eq 1 ] && echo y || echo ies))"
                return
            fi
        done
        bad "duckdb not Connected after 5 retries (~15s)"
        hint "run: uvx mcp-server-motherduck --help   # warm the uvx cache, then: $REPO_ROOT/install.sh --auto-register"
        record_fail "mcp-servers-down(duckdb)"
        return
    fi
    local configured=$((6 - ${#unconfigured[@]} - ${#pending[@]}))
    if [ ${#missing[@]} -eq 0 ]; then
        ok "all $configured configured stack server(s) Connected"
    elif [ ${#missing[@]} -ge 3 ] && [ ${#missing[@]} -eq "$configured" ]; then
        # All (or nearly all) servers down = Claude Code not running or not restarted.
        # Re-registering with --auto-register cannot fix a missing session.
        bad "not Connected: ${missing[*]}"
        hint "restart Claude Code — MCP servers only show Connected inside an active session; --auto-register will not help"
        record_fail "mcp-servers-down(${missing[0]})"
    else
        bad "not Connected: ${missing[*]}"
        hint "run: $REPO_ROOT/install.sh --auto-register"
        record_fail "mcp-servers-down(${missing[0]})"
    fi
}

# ----- 3. jcodemunch at venv path (NOT uvx) --------------------------------
check_jcodemunch_path() {
    step "jcodemunch — stack venv binary (not uvx)"
    local output reg
    local project_venv="$REPO_ROOT/.venv/bin/jcodemunch-mcp"
    # Windows venvs expose Scripts/<tool>.exe instead of bin/<tool>.
    local project_venv_win="$REPO_ROOT/.venv/Scripts/jcodemunch-mcp.exe"
    output="$(claude mcp get jcodemunch 2>&1)" || {
        bad "claude mcp get jcodemunch failed"
        record_fail "jcodemunch-get"
        return
    }
    # `claude mcp get` no longer prints the server command (it reports scope and
    # status only), so fall back to `mcp list`, which still shows the full path.
    if ! printf '%s\n' "$output" | grep -q 'jcodemunch-mcp'; then
        output="$output
$(claude mcp list 2>&1 | grep -F 'jcodemunch:' || true)"
    fi
    if printf '%s\n' "$output" | grep -qF "$project_venv" \
       || printf '%s\n' "$output" | grep -qF "$project_venv_win" \
       || printf '%s\n' "$output" | grep -qF "$(cygpath -w "$project_venv_win" 2>/dev/null || echo "$project_venv_win")"; then
        ok "jcodemunch -> stack venv binary"
    elif printf '%s\n' "$output" | grep -qE "$HOME/.code-index/local-.+/jcodemunch-mcp"; then
        local actual_path
        actual_path=$(printf '%s\n' "$output" | grep -oE "[^ ]+jcodemunch-mcp" | head -1)
        ok "jcodemunch -> $actual_path (code-index venv — updated by reindex)"
    elif reg="$(printf '%s\n' "$output" | grep -oE '/[^ ]+/\.venv/bin/jcodemunch-mcp' | head -1)"
         [ -f "${reg%/.venv/*}/healthcheck.sh" ] && [[ "$(scheduled_jobs)" != *uncle-j-auto-maintain* ]]; then
        WORKER_STACK="${reg%/.venv/*}"
        if [ -x "$reg" ]; then
            ok "jcodemunch -> $reg (worker account)"
        else
            bad "jcodemunch is registered at $reg, which is missing or not executable"
            hint "rebuild the venv in $WORKER_STACK"
            record_fail "jcodemunch-path-broken"
        fi
    else
        bad "jcodemunch not at a known venv path — may be uvx or stale local-scope registration"
        hint "run: claude mcp remove jcodemunch -s local ; claude mcp remove jcodemunch -s project"
        record_fail "jcodemunch-wrong-scope"
    fi
}

# ----- 3b. venv SQLite is the WAL-race-fixed 3.51.3 (vendored pysqlite3) ----
# A bare `uv sync` used to silently revert pysqlite3 to the PyPI 3.51.1 wheel
# (WAL data-race bug). pyproject pins a vendored 3.51.3 wheel; this asserts the
# pin held, so a future Python-bump fallback to PyPI fails LOUD instead of silent.
check_sqlite_version() {
    step "venv SQLite — >= 3.51.3 (WAL data-race fix present)"
    local want="3.51.3" got py
    # Windows venvs use Scripts/; .venv/bin is a compat symlink that may be absent
    # if the venv was just rebuilt (see scripts/win/venv-compat.sh).
    py="${WORKER_STACK:-$REPO_ROOT}/.venv/bin/python"
    [ -x "$py" ] || py="$REPO_ROOT/.venv/Scripts/python.exe"
    got="$("$py" -c 'import sqlite3; print(sqlite3.sqlite_version)' 2>/dev/null)" || {
        bad "could not query venv sqlite3 version"
        hint "run: $REPO_ROOT/install.sh   # rebuilds the venv + pysqlite3 patch"
        record_fail "sqlite-version-unknown"
        return
    }
    # The requirement is the WAL data-race FIX, which landed in 3.51.3 — so any
    # LATER version also satisfies it. Asserting equality made a strictly safer
    # SQLite fail the check: the uv-managed CPython 3.11.15 on Windows statically
    # links 3.53.1, which is past the fix and needs no vendored pysqlite3 at all.
    if [ "$got" = "$want" ] || \
       [ "$(printf '%s\n%s\n' "$want" "$got" | sort -V | head -1)" = "$want" ]; then
        ok "venv sqlite3 = $got (>= $want, WAL-race fix present)"
    else
        bad "venv sqlite3 = $got, need >= $want — WAL data-race bug present"
        hint "run: bash $REPO_ROOT/scripts/build-vendored-pysqlite3.sh   # rebuild wheel for this Python, then uv lock && uv sync"
        record_fail "sqlite-version($got)"
    fi
}

# ----- 4. MCP_TIMEOUT = 60000 ----------------------------------------------
check_mcp_timeout() {
    step "settings.json — MCP_TIMEOUT=60000"
    local actual
    actual="$(python3 -c 'import json,os; print(json.load(open(os.path.expanduser("~/.claude/settings.json")))["env"].get("MCP_TIMEOUT","<unset>"))' 2>/dev/null)"
    if [ "$actual" = "60000" ]; then
        ok "MCP_TIMEOUT=60000"
    elif [ "$actual" = "<unset>" ] && not_here "MCP_TIMEOUT"; then
        return
    else
        bad "MCP_TIMEOUT=$actual (expected 60000)"
        hint "re-run: $REPO_ROOT/install.sh    # step 5b rewrites the setting"
        record_fail "mcp-timeout"
    fi
}

# Helper: returns non-empty if Langfuse is configured (LANGFUSE_PUBLIC_KEY in settings.json).
# Gates all three Langfuse checks — skip silently when Langfuse was never installed.
_langfuse_configured() {
    python3 -c \
        'import json,os,sys; d=json.load(open(os.path.expanduser("~/.claude/settings.json"))); sys.stdout.write(d.get("env",{}).get("LANGFUSE_PUBLIC_KEY",""))' \
        2>/dev/null || true
}

# ----- 5. Langfuse compose health ------------------------------------------
_langfuse_local() {
    case "${LANGFUSE_LOCAL-auto}" in
        1) return 0 ;;
        0) return 1 ;;
        auto)
            docker ps -a --format '{{.Names}}' 2>/dev/null | grep -i langfuse >/dev/null ||
                docker volume ls --format '{{.Name}}' 2>/dev/null | grep -i langfuse >/dev/null
            ;;
        *) return 2 ;;
    esac
}

check_langfuse_compose() {
    step "Langfuse compose — 6 up, 4 healthy"
    local compose="$REPO_ROOT/claude-code-langfuse-template/docker-compose.yml"
    _langfuse_local || {
        if [[ $? == 2 ]]; then
            bad "LANGFUSE_LOCAL must be auto, 1 or 0"
            record_fail "langfuse-local-invalid"
        else
            na "Langfuse compose not set up on this host"
        fi
        return
    }
    # comfy_job parks langfuse + immich to free RAM; a SIGKILLed run never restarts them
    # (11-21: down 18 h). Its marker names them; restore when the run that wrote it is gone.
    if [ -f "$REPO_ROOT/state/comfy-parked.json" ]; then
        local restored
        if restored="$(timeout 200 python3 "$REPO_ROOT/scripts/comfy_job.py" --restore-parked 2>&1)"; then
            ok "comfy_job park marker found: ${restored##*$'\n'}"
        else
            bad "comfy_job could not restore parked containers: $restored"
            hint "check Docker and retry: python3 $REPO_ROOT/scripts/comfy_job.py --restore-parked"
            record_fail "comfy-restore-parked"
        fi
    fi
    if [ ! -f "$compose" ]; then
        bad "compose file missing: $compose"
        hint "run: $REPO_ROOT/install-langfuse.sh"
        record_fail "langfuse-compose-missing"
        return
    fi
    local json
    json="$(docker compose -f "$compose" ps --format json 2>&1)" || {
        bad "docker compose ps failed"
        hint "check: docker info    # is the docker daemon running?"
        record_fail "docker-down"
        return
    }
    # --format json in compose v2 prints one JSON object per line (ndjson) on Linux.
    local total running healthy
    total="$(printf '%s\n' "$json" | awk 'NF' | wc -l)"
    running="$(printf '%s\n' "$json" | awk 'NF' | python3 -c 'import sys,json; print(sum(1 for L in sys.stdin if json.loads(L).get("State")=="running"))')"
    healthy="$(printf '%s\n' "$json" | awk 'NF' | python3 -c 'import sys,json; print(sum(1 for L in sys.stdin if json.loads(L).get("Health")=="healthy"))')"
    if [ "$total" -ge 6 ] && [ "$running" -ge 6 ] && [ "$healthy" -ge 4 ]; then
        ok "$running running, $healthy healthy"
    else
        bad "compose state: total=$total running=$running healthy=$healthy (want >=6 running, >=4 healthy)"
        hint "run: docker compose -f $compose up -d"
        record_fail "langfuse-unhealthy"
    fi
}

# ----- 6. Langfuse /api/public/health --------------------------------------
check_langfuse_api() {
    step "Langfuse API — /api/public/health"
    local host=http://localhost:3050
    if [[ ${LANGFUSE_LOCAL-} == 0 ]]; then
        host="${LANGFUSE_HOST:-}"
        if [[ -z $host ]]; then
            host="$(python3 -c 'import json,os; print(json.load(open(os.path.expanduser("~/.claude/settings.json")))["env"].get("LANGFUSE_HOST",""))' 2>/dev/null || true)"
        fi
        if [[ -z $host || -z ${LANGFUSE_PUBLIC_KEY:-$(_langfuse_configured)} ]]; then
            na "Langfuse API not configured"
            return
        fi
    elif ! _langfuse_local; then
        na "Langfuse API not set up on this host"
        return
    fi
    local body
    body="$(curl -s --max-time 3 -- "${host%/}/api/public/health" 2>&1)"
    if printf '%s' "$body" | grep -q '"status":"OK"'; then
        ok "status=OK"
    else
        bad "health endpoint did not return status=OK — got: $(printf '%s' "$body" | head -c 80)"
        if [[ ${LANGFUSE_LOCAL-} == 0 ]]; then
            hint "Check LANGFUSE_HOST and remote service availability"
        else
            hint "run: docker compose -f $REPO_ROOT/claude-code-langfuse-template/docker-compose.yml logs --tail=50 langfuse-web"
        fi
        record_fail "langfuse-api"
    fi
}

# ----- 7. langfuse SDK importable from stack venv --------------------------
check_langfuse_sdk() {
    step "Langfuse SDK — importable from stack venv"
    if [[ -z "$(_langfuse_configured)" ]]; then
        ok "Langfuse not configured — skipping"
        return
    fi
    local py="$REPO_ROOT/.venv/bin/python"
    if [ ! -x "$py" ]; then
        bad "stack venv python missing at $py"
        hint "run: $REPO_ROOT/install.sh"
        record_fail "venv-python-missing"
        return
    fi
    if "$py" -c "from langfuse import Langfuse" >/dev/null 2>&1; then
        ok "from langfuse import Langfuse -> OK"
    else
        bad "langfuse not importable from $py — Stop hook silently dies without this"
        hint "run: cd $REPO_ROOT && uv sync --inexact --frozen --group tracing   (or re-run install-langfuse.sh)"
        record_fail "langfuse-sdk-missing"
    fi
}

# ----- 8. skills installed --------------------------------------------------
_REQUIRED_SKILLS=(dream-synthesizer outcomes orchestrator per-task-review-cycle post-upgrade-mcp-integration)

check_skills() {
    step "skills — dreaming, outcomes, orchestrator installed"
    local missing=0
    for skill in "${_REQUIRED_SKILLS[@]}"; do
        if [ "$skill" = dream-synthesizer ]; then
            case "$(dreaming_state)" in
                off)
                    na "skill: $skill (dreaming disabled on this host)"
                    continue
                    ;;
                not-set-up)
                    na "skill: $skill (dreaming not set up on this host)"
                    hint "dreaming not set up on this host (features/dreaming/install.sh)"
                    continue
                    ;;
            esac
        fi
        if [ -f "$HOME/.claude/skills/$skill/SKILL.md" ]; then
            ok "skill: $skill"
        else
            bad "skill missing: $skill"
            hint "run: bash $REPO_ROOT/install-reliability.sh  (or for dream-synthesizer: bash $REPO_ROOT/features/dreaming/install.sh)"
            record_fail "skill-$skill"
            missing=$((missing+1))
        fi
    done
    case "$(dreaming_state)" in
        off)
            na "/dream slash command (dreaming disabled on this host)"
            ;;
        not-set-up)
            na "/dream slash command (dreaming not set up on this host)"
            hint "dreaming not set up on this host (features/dreaming/install.sh)"
            ;;
        on)
            if [ -f "$HOME/.claude/commands/dream.md" ]; then
                ok "/dream slash command installed"
            else
                bad "/dream command missing"
                hint "run: bash $REPO_ROOT/features/dreaming/install.sh"
                record_fail "dream-command"
            fi
            ;;
    esac
    if feature_disabled session-stats; then
        na "/stats slash command + stats cron (session-stats disabled on this host)"
        return
    fi
    if [ -f "$HOME/.claude/commands/stats.md" ]; then
        ok "/stats slash command installed"
    elif ! not_here "/stats slash command"; then
        bad "/stats command missing"
        hint "run: bash $REPO_ROOT/features/session-stats/install.sh"
        record_fail "stats-command"
    fi
    if bash "$REPO_ROOT/features/session-stats/stats.sh" --dry-run >/dev/null 2>&1; then
        ok "stats.sh --dry-run exits 0"
    else
        bad "stats.sh --dry-run failed"
        hint "check: bash $REPO_ROOT/features/session-stats/stats.sh --dry-run"
        record_fail "stats-dry-run"
    fi
    if [[ "$(scheduled_jobs)" == *uncle-j-session-stats* ]]; then
        ok "session-stats cron registered"
    elif ! not_here "session-stats cron"; then
        bad "session-stats cron not registered"
        hint "run: bash $REPO_ROOT/features/session-stats/install.sh"
        record_fail "stats-cron"
    fi
}

# ----- 8b. every skill in the repo is installed ------------------------------
# A pull that brings a new skill doesn't link it. On 2026-05-26 sessions answered "Unknown skill" until
# install-reliability.sh was run.
check_every_skill_installed() {
    step "global-skills — every skill in the repo is installed"
    local dir name count=0 missing=()
    for dir in "$REPO_ROOT"/global-skills/*/; do
        [ -f "$dir/SKILL.md" ] || continue
        count=$((count + 1))
        name="$(basename "$dir")"
        [ -f "$HOME/.claude/skills/$name/SKILL.md" ] || missing+=("$name")
    done
    if [ "${#missing[@]}" -eq 0 ]; then
        ok "all $count skills installed"
    else
        bad "${#missing[@]} of $count skills not installed: ${missing[*]:0:5}$([ "${#missing[@]}" -le 5 ] || echo " ...")"
        hint "run: bash $REPO_ROOT/install-reliability.sh, then restart Claude Code"
        record_fail "skills-not-installed"
    fi
}

# ----- 9a. agentskills.io compliance: name matches folder, description present -----
# Parses the frontmatter as YAML (a grep passed an unquoted-colon description that strict
# parsers reject) and requires '---' on line 1 (Gemini CLI / Antigravity skip the skill otherwise).
check_skill_compliance() {
    step "skills — agentskills.io compliance (frontmatter on line 1, valid YAML, name matches folder, description)"
    local skills_dir="$REPO_ROOT/global-skills"
    local py="$REPO_ROOT/.venv/bin/python"; [[ -x "$py" ]] || py=python3
    local out rc=0
    out="$("$py" - "$skills_dir" <<'PY'
import pathlib
import sys

try:
    import yaml
except ImportError:
    print("NOYAML")
    sys.exit(0)

root = pathlib.Path(sys.argv[1])
count = 0
for d in sorted(p for p in root.iterdir() if p.is_dir()):
    count += 1
    f = d / "SKILL.md"
    if not f.is_file():
        print(f"FAIL\t{d.name}\tmissing SKILL.md")
        continue
    text = f.read_text(encoding="utf-8", errors="replace")
    if text.split("\n", 1)[0].rstrip("\r") != "---":
        print(f"FAIL\t{d.name}\tline 1 is not '---' (Gemini CLI / Antigravity skip the skill)")
        continue
    end = text.find("\n---", 3)
    if end == -1:
        print(f"FAIL\t{d.name}\tno closing '---' for the frontmatter")
        continue
    try:
        fm = yaml.safe_load(text[3:end]) or {}
    except yaml.YAMLError as e:
        print(f"FAIL\t{d.name}\tfrontmatter is not valid YAML: {str(e).splitlines()[0]}")
        continue
    if not isinstance(fm, dict):
        print(f"FAIL\t{d.name}\tfrontmatter is not a mapping")
        continue
    if str(fm.get("name", "")) != d.name:
        print(f"FAIL\t{d.name}\tname: '{fm.get('name', '')}' does not match folder")
    desc = fm.get("description")
    if not isinstance(desc, str) or not desc.strip():
        print(f"FAIL\t{d.name}\tmissing description")
print(f"COUNT\t{count}")
PY
)" || rc=$?

    if (( rc != 0 )); then
        bad "skill compliance checker crashed (rc=$rc)"
        hint "run: $py -c 'import yaml' and check $skills_dir"
        record_fail "skill-compliance-checker"
        return
    fi
    if [[ "$out" == NOYAML* ]]; then
        warn "skill compliance not checked: pyyaml missing for $py"
        hint "run: bash $REPO_ROOT/install.sh (rebuilds the stack venv)"
        return
    fi

    local failed=0 kind folder reason count=0
    while IFS=$'\t' read -r kind folder reason; do
        case "$kind" in
            FAIL)
                bad "skill: $folder — $reason"
                hint "edit $skills_dir/$folder/SKILL.md"
                record_fail "skill-compliance-$folder"
                failed=$((failed + 1))
                ;;
            COUNT) count="$folder" ;;
        esac
    done <<< "$out"
    (( failed == 0 )) && ok "all $count global skills agentskills.io compliant"
    return 0
}

# ----- agents installed -----
check_agents() {
    step "agents — core agents installed"
    local missing=0 src agent
    # Every agent shipped in global-agents/ (one since 2026-10-23), not a fixed list.
    for src in "$REPO_ROOT"/global-agents/*.md; do
        [ -f "$src" ] || continue
        agent="$(basename "$src" .md)"
        if [ -f "$HOME/.claude/agents/${agent}.md" ]; then
            ok "agent: $agent"
        else
            bad "agent missing: $agent"
            hint "run: bash $REPO_ROOT/install-reliability.sh"
            record_fail "agent-$agent"
            missing=$((missing+1))
        fi
    done
}


# ----- 9d. crons: all expected jobs registered -----------------------------
check_crons() {
    step "scheduled jobs — Uncle J jobs registered"
    local tab
    tab="$(scheduled_jobs)"
    local missing=()
    local expected=(
        uncle-j-auto-maintain
        uncle-j-healthcheck-notify
        uncle-j-jcodemunch-reindex
        uncle-j-jdocmunch-reindex
        uncle-j-memweave-sync
    )
    feature_disabled session-stats || expected+=(uncle-j-session-stats)
    case "$(dreaming_state)" in
        on) expected+=(uncle-j-dreaming) ;;
        not-set-up)
            na "job: uncle-j-dreaming (dreaming not set up on this host)"
            hint "dreaming not set up on this host (features/dreaming/install.sh)"
            ;;
    esac
    feature_disabled healthcheck-notify && expected=("${expected[@]/uncle-j-healthcheck-notify}")

    # Native pattern match, not `printf | grep -q`: under `set -o pipefail`
    # grep -q exits at the first hit and closes the pipe, printf takes SIGPIPE,
    # and pipefail turns a successful match into a non-zero pipeline. Harmless
    # against a short crontab, but schtasks emits ~75KB, so printf is always
    # still writing — every registered job reported as missing.
    for label in "${expected[@]}"; do
        [ -z "$label" ] && continue
        if [[ "$tab" == *"$label"* ]]; then
            ok "job: $label"
        else
            missing+=("$label")
        fi
    done
    if [ ${#missing[@]} -gt 0 ]; then
        not_here "jobs ${missing[*]}" && return
        for m in "${missing[@]}"; do
            bad "job missing: $m"
        done
        if [ "$PLATFORM" = "windows" ]; then
            hint "run: bash $REPO_ROOT/scripts/win/schedule-tasks.sh   (registers Task Scheduler jobs)"
        else
            hint "run: bash $REPO_ROOT/install.sh   (re-registers crons)"
        fi
        record_fail "cron-missing(${missing[0]})"
    fi
}

# ----- 9e. stack freshness: all git packages at HEAD -----------------------
check_stack_freshness() {
    step "stack freshness — packages at HEAD"
    local freshness_exit=0
    bash "$REPO_ROOT/scripts/check-stack-freshness.sh" >/dev/null 2>&1 || freshness_exit=$?
    if [ "$freshness_exit" -eq 0 ]; then
        ok "all packages at HEAD"
    else
        warn "one or more packages behind HEAD — run check-stack-freshness.sh for details"
        hint "run: cd $REPO_ROOT && uv lock --upgrade-package jcodemunch-mcp --upgrade-package jdatamunch-mcp --upgrade-package jdocmunch-mcp && uv sync --inexact"
    fi
}

# ----- stack venv lock drift ----------------------------------------------
check_lock_drift() {
    step "stack venv — uv.lock drift"
    local py="$REPO_ROOT/.venv/bin/python" output status=0
    [ -x "$py" ] || py="$REPO_ROOT/.venv/Scripts/python.exe"
    if [ ! -x "$py" ]; then
        warn "lock drift check unavailable: stack venv Python missing"
        return
    fi
    output="$("$py" "$REPO_ROOT/scripts/lock_drift.py" 2>&1)" || status=$?
    case "$status" in
        0) ok "$output" ;;
        1)
            warn "$output"
            if [[ "$output" == *"unexpected packages:"* ]]; then
                hint 'add the package to uv.lock with uv add, or list it in config/venv-extras.txt with a reason; one that nothing requires or imports is an orphan uv sync --inexact kept, and removing it (the command above) is William'\''s call'
            fi
            if [[ "$output" == *"not as locked:"* ]]; then
                hint 'commit the pending uv.lock bump, or run: uv sync --inexact (never bare uv sync: it strips the extras)'
            fi
            ;;
        *) warn "$output" ;;
    esac
}

# ----- main checkout behind origin/main ----------------------------------------
# 2026-12-06: the main checkout sat at #555 for 2.7 h while main moved on, because a local uv.lock edit made every
# fast-forward abort and nothing said so; hooks and crons ran old code. --quick reads the last fetched origin/main
# (no network); --full fetches first.
check_main_sync() {
    step "main checkout — at origin/main"
    local output status=0 fetch=(--no-fetch)
    [ "$MODE" = "full" ] && fetch=()
    output="$(timeout 40 python3 "$REPO_ROOT/scripts/sync_main.py" --check "${fetch[@]}" --repo "$REPO_ROOT" 2>&1)" \
        || status=$?
    if [ "$status" -eq 0 ]; then
        ok "$output"
    else
        warn "$output"
        hint "run: just sync-main   (fast-forwards; drops only a uv.lock identical to origin/main's, never other changes)"
    fi
}

# ----- 9f. git post-merge hook wired ---------------------------------------
check_post_merge_hook() {
    step "git — post-merge hook wired"
    local hook="$REPO_ROOT/.git/hooks/post-merge"
    local expected_target="$REPO_ROOT/scripts/post-merge-hook.sh"
    if [ -L "$hook" ] && [ "$(readlink "$hook")" = "$expected_target" ]; then
        ok "post-merge hook -> $expected_target"
    elif [ -x "$hook" ]; then
        bad "post-merge hook exists but is not the expected symlink"
        hint "run: ln -sfn $expected_target $hook"
        record_fail "post-merge-hook-wrong"
    else
        not_here "post-merge hook" && return
        bad "post-merge hook not installed"
        hint "run: ln -sfn $expected_target $hook"
        record_fail "post-merge-hook-missing"
    fi
}

# ----- MEMORY.md: stale-entry advisory scan --------------------------------
check_memory_staleness() {
    step "MEMORY.md: stale-entry advisory scan"
    local mem_path
    mem_path="$HOME/.claude/projects/$(printf '%s' "$REPO_ROOT" | tr '/' '-')/memory/MEMORY.md"
    if [ ! -f "$mem_path" ]; then
        ok "MEMORY.md not found — skipping"
        return
    fi
    local stale_lines
    stale_lines="$(grep -iE "\b(pending|awaiting|needs [a-z]|consider filing|not yet|TODO|FIXME)\b" "$mem_path" 2>/dev/null || true)"
    if [ -z "$stale_lines" ]; then
        ok "no stale-keyword matches in MEMORY.md"
    else
        warn "MEMORY.md contains entries worth verifying before treating as current fact:"
        while IFS= read -r line; do
            printf '  → %s\n' "$line"
        done <<< "$stale_lines"
        hint "cross-check flagged entries against git log / source before reporting"
    fi
}

# jdocmunch-reindex.sh only refreshes indexes that exist, so it can't be the fix for a missing one.
docs_index_command() {
    local pattern
    printf '%q index-local --path %q --name Uncle-J-s-Refinery --no-ai-summaries' \
        "${WORKER_STACK:-$REPO_ROOT}/.venv/bin/jdocmunch-mcp" "$REPO_ROOT"
    while IFS= read -r pattern || [ -n "$pattern" ]; do
        case "$pattern" in ""|\#*) continue ;; esac
        printf ' --extra-ignore-pattern %q' "$pattern"
    done 2>/dev/null <"$REPO_ROOT/config/docs-index-ignore.txt"
}

# ----- 9h. jdocmunch index populated and fresh -------------------------------
# NB: this deliberately does NOT count entries in ~/.doc-index. That directory
# holds exactly two entries (local/ and _savings.json) regardless of how many
# repos are indexed — an `ls | wc -l` there reports "2 repo(s)" even when the
# index is completely empty. It read as OK for months while indexes went stale.
# Repos live in ~/.doc-index/local/<name>.json; freshness comes from each
# manifest's head_sha vs its source root's current git HEAD.
check_docmunch_indexed() {
    step "jdocmunch — index populated and fresh"
    local idx="$HOME/.doc-index/local"
    local py="${WORKER_STACK:-$REPO_ROOT}/.venv/bin/python"

    if [ ! -d "$idx" ]; then
        not_here "jdocmunch index" && return
        bad "jdocmunch index is empty — docs not searchable via jdocmunch"
        hint "$(docs_index_command)"
        record_fail "jdocmunch-empty-index"
        return
    fi
    if [ ! -x "$py" ]; then
        warn "jdocmunch freshness unverified — python not found at $py"
        return
    fi

    # Emits: "<STATUS>\t<name>\t<detail>", one per indexed repo.
    # STATUS is OK | STALE | BROKEN.
    local report
    report=$("$py" - "$idx" <<'PY_EOF'
import json, os, pathlib, subprocess, sys

idx = pathlib.Path(sys.argv[1])
# Keep in sync with SIDECARS in scripts/jdocmunch-reindex.sh.
SIDECARS = (".related.json", ".terms.json", ".boilerplate.json", ".duplicates.json",
            ".summary.json")

for manifest in sorted(idx.glob("*.json")):
    if any(manifest.name.endswith(s) for s in SIDECARS):
        continue
    name = manifest.name[: -len(".json")]
    try:
        with manifest.open() as fh:
            data = json.load(fh)
        # NB: sections is a list on disk; section_count only exists in the MCP
        # layer's response, not in the manifest.
        n_sections = len(data.get("sections") or [])
    except Exception as exc:  # also JSON of another shape: a crash here would read as "no index"
        print(f"BROKEN\t{name}\tmanifest unreadable ({type(exc).__name__})")
        continue

    # A zero-section index does not error on search — it silently returns
    # nothing, which reads as "no results" rather than "index is broken".
    if not n_sections:
        print(f"BROKEN\t{name}\tindex has 0 sections")
        continue

    root = data.get("source_root") or ""
    if not root or not os.path.isdir(root):
        print(f"BROKEN\t{name}\tsource root missing: {root or '(unset)'}")
        continue

    if not os.path.exists(os.path.join(root, ".git")):
        print(f"OK\t{name}\t{n_sections} sections (non-git source)")
        continue

    try:
        head = subprocess.run(
            ["git", "-C", root, "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
    except Exception:
        head = ""
    recorded = (data.get("head_sha") or "").strip()
    if head and recorded and head != recorded:
        behind = subprocess.run(
            ["git", "-C", root, "rev-list", "--count", f"{recorded}..{head}"],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip() or "?"
        print(f"STALE\t{name}\t{behind} commit(s) behind (indexed {recorded[:8]}, HEAD {head[:8]})")
    else:
        print(f"OK\t{name}\t{n_sections} sections at HEAD {recorded[:8]}")
PY_EOF
    )

    if [ -z "$report" ]; then
        not_here "jdocmunch index" && return
        bad "jdocmunch index has no repo manifests in $idx"
        hint "$(docs_index_command)"
        record_fail "jdocmunch-empty-index"
        return
    fi

    # The Refinery's own docs are what this harness reads constantly, so its
    # index is gated hard. Other repos are reported but do not fail the run.
    local self_status="" self_detail="" total=0 degraded=0
    while IFS=$'\t' read -r status name detail; do
        [ -z "$status" ] && continue
        total=$((total + 1))
        [ "$status" = "STALE" ] && feature_disabled "uncle-j-jdocmunch-reindex" && status="OFF"
        [[ "$status" == OK || "$status" == OFF ]] || degraded=$((degraded + 1))
        if [ "$name" = "Uncle-J-s-Refinery" ]; then
            self_status="$status"
            self_detail="$detail"
        elif [[ "$status" != OK && "$status" != OFF ]]; then
            warn "jdocmunch/$name: $detail"
        fi
    done <<<"$report"

    case "$self_status" in
        OK)
            ok "jdocmunch: ${total} repo(s) indexed, Refinery index current — $self_detail"
            ;;
        OFF)
            na "jdocmunch Refinery index is $self_detail; re-indexing is disabled on this host (state/disabled-features)"
            ;;
        STALE|BROKEN)
            if [ "$self_status" = STALE ] && [ -n "${WORKER_STACK:-}" ]; then
                warn "jdocmunch Refinery index is stale — $self_detail; no job refreshes it on this worker account"
                hint "$(docs_index_command)"
            else
                bad "jdocmunch Refinery index $self_status — $self_detail"
                # The reindex job skips a broken index, and index-local can't replace an unreadable file.
                case "$self_status:$self_detail" in
                    STALE:*) hint "bash $REPO_ROOT/scripts/jdocmunch-reindex.sh" ;;
                    BROKEN:"manifest unreadable"*) hint "$(printf 'mv %q{,.broken} && ' "$idx/Uncle-J-s-Refinery.json")$(docs_index_command)" ;;
                    *) hint "$(docs_index_command) --rebuild" ;;
                esac
                record_fail "jdocmunch-index-stale"
            fi
            ;;
        *)
            if ! not_here "jdocmunch index for Uncle-J-s-Refinery"; then
                bad "jdocmunch has no index for Uncle-J-s-Refinery — project docs not searchable"
                hint "$(docs_index_command)"
                record_fail "jdocmunch-index-missing"
            fi
            ;;
    esac

    [ "$degraded" -gt 0 ] && warn "jdocmunch: ${degraded}/${total} repo index(es) stale or broken"
    return 0
}

# ----- working tree: no leaked Langfuse credentials -----------------------
# Scoped intentionally to Langfuse keys (sk-lf-*) only.
# For broader secret scanning use gitleaks or trufflehog.
check_secrets() {
    step "working tree: Langfuse credentials scan"
    local pattern='sk-lf-[a-f0-9]{16,}'
    local hits
    hits="$(cd "$REPO_ROOT" && git grep -E "$pattern" 2>/dev/null || true)"
    if [ -z "$hits" ]; then
        ok "no sk-lf-* Langfuse keys in tracked files"
    else
        bad "Langfuse secret key found in tracked files"
        printf '%s\n' "$hits" | head -3 >&2
        hint "add the file to .gitignore or rotate the key and redact"
        record_fail "secrets"
    fi
}

# ----- clean-room wall: REA absent from this account -------------------------
# global-skills/clean-room-rebuild keeps REA (morluto/rea) away from the
# Implementer's account. An agent can run anything its account can, so REA
# installed here is a route across the wall whatever the MCP config says, and
# `rea setup` (which REA's install.sh starts on its own in a terminal) also
# registers it in the top-level mcpServers of .claude.json and installs its
# skill globally. Identifiers are REA's own: package "rea-agents", bin "rea",
# mcpServerKey "rea", skillName "reverse-engineer-anything" (src/identity.ts).
# This proves absence of REA only; real isolation (another machine, or a
# sandboxed Implementer) is the skill's job and can't be checked from here.
# A host that uses REA globally on purpose opts out via state/disabled-features.
check_clean_room_wall() {
    step "clean-room wall: REA absent from this account"
    if feature_disabled "clean-room-wall"; then
        na "clean-room-wall disabled on this host"
        return 0
    fi
    local config_dir="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
    local config_json="${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json"
    local found=""
    if [ -f "$config_json" ] && python3 -I -c '
import json, sys
try:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
except (OSError, ValueError):
    sys.exit(1)
servers = doc.get("mcpServers") if isinstance(doc, dict) else None
sys.exit(0 if isinstance(servers, dict) and "rea" in servers else 1)
' "$config_json"; then
        found="user-scope MCP server 'rea' in $config_json"
    fi
    if [ -d "$config_dir/skills/reverse-engineer-anything" ]; then
        found="${found:+$found; }skill $config_dir/skills/reverse-engineer-anything"
    fi
    local rea_bin
    rea_bin="$(command -v rea 2>/dev/null || true)"
    [ -n "$rea_bin" ] && found="${found:+$found; }'rea' on PATH at $rea_bin"
    # REA's install.sh uses --prefix ~/.local on Linux; a plain global npm
    # install lands under npm's own prefix, which may differ.
    local npm_root="" pkg_dir
    command -v npm >/dev/null 2>&1 && npm_root="$(timeout 10 npm root -g 2>/dev/null || true)"
    for pkg_dir in "$HOME/.local/lib/node_modules/rea-agents" ${npm_root:+"$npm_root/rea-agents"}; do
        [ -d "$pkg_dir" ] && found="${found:+$found; }package $pkg_dir"
    done
    if [ -z "$found" ]; then
        ok "REA not installed, registered, or in skills"
    else
        bad "REA is reachable from this account: $found"
        # Deliberately not a "run:" hint: --fixall must never delete on its own.
        hint "uninstall rea-agents from this account (npm uninstall --global rea-agents, with --prefix ~/.local if REA's install.sh put it there), claude mcp remove --scope user rea, delete $config_dir/skills/reverse-engineer-anything; keep REA on the isolated Investigator side (global-skills/clean-room-rebuild); or opt out: echo clean-room-wall >> state/disabled-features"
        record_fail "clean-room-wall"
    fi
}

# ----- 9i. jcodemunch index not stale --------------------------------------
check_jcodemunch_index_fresh() {
    step "jcodemunch — index up to date with git HEAD"
    if feature_disabled "uncle-j-jcodemunch-reindex"; then
        na "disabled on this host (state/disabled-features)"
        return
    fi
    local stamp="$REPO_ROOT/state/jcodemunch-last-indexed.sha"
    local current_head
    current_head=$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo "unknown")
    if [[ ! -f "$stamp" ]]; then
        not_here "jcodemunch reindex stamp" && return
        bad "jcodemunch index has never been stamped — run: bash $REPO_ROOT/scripts/jcodemunch-reindex.sh"
        hint "run: bash $REPO_ROOT/scripts/jcodemunch-reindex.sh"
        record_fail "jcodemunch-not-indexed"
        return
    fi
    local indexed_head
    indexed_head=$(cat "$stamp" 2>/dev/null | tr -d '[:space:]')
    if [[ "$indexed_head" == "$current_head" ]]; then
        ok "jcodemunch index at HEAD ($current_head)"
    else
        local behind
        behind=$(git -C "$REPO_ROOT" rev-list --count "${indexed_head}..${current_head}" 2>/dev/null || echo "?")
        bad "jcodemunch index is ${behind} commit(s) stale (indexed=$indexed_head current=$current_head)"
        hint "run: bash $REPO_ROOT/scripts/jcodemunch-reindex.sh"
        record_fail "jcodemunch-index-stale"
    fi
}

# ----- 9i2. local main has nothing the remote lacks -------------------------
# Warn, never fail: unpushed commits lose nothing yet, but they ride into the next
# branch. The 03:00 auto-maintain agent is the usual source (it commits, never pushes).
check_local_main_unpushed() {
    step "git — local main has no commits origin lacks"
    local out rc
    out=$(bash "$REPO_ROOT/scripts/check-local-main-unpushed.sh" "$REPO_ROOT" 2>/dev/null)
    rc=$?
    if [[ $rc -eq 1 ]]; then
        warn "unpushed local main: ${out#AHEAD * }"
        hint "check: git -C $REPO_ROOT log --oneline origin/main..main ; land them via branch -> PR -> merge, never a direct push to main"
    elif [[ "$out" == SKIP* ]]; then
        warn "unpushed-main check skipped: ${out#SKIP }"
    else
        ok "${out#OK }"
    fi
}

# ----- 9j. no untracked global-skills files --------------------------------
check_untracked_skills() {
    step "global-skills — no untracked SKILL.md files"
    local untracked
    untracked=$(git -C "$REPO_ROOT" status --porcelain 2>/dev/null \
        | grep "^?? global-skills/" || true)
    if [[ -z "$untracked" ]]; then
        ok "no untracked global-skills files"
    else
        local count
        count=$(printf '%s\n' "$untracked" | wc -l)
        bad "${count} untracked global-skills entry(ies) not yet committed"
        printf '%s\n' "$untracked" | while IFS= read -r line; do
            printf '        %s\n' "$line"
        done >&2
        hint 'Reply "promote <id>" to the Telegram draft from auto-maintain, or land the skill via branch -> PR -> merge.'
        record_fail "untracked-skills"
    fi
}

# ----- 9j2. delegate failures in the last 24 h ---------------------------------
# A warning, never a fail: quota runs out by design. It exists so failures reach the Refinery
# even when the session that hit them gave up quietly (William, 2026-11-29: agy's login had
# been expired for a week, read as quota). Reads the delegate server's own log, so it still
# works if the delegate-trouble hook stops seeing results.
check_delegate_trouble() {
    step "delegate — failures in the last 24 h"
    local log="$REPO_ROOT/state/delegate.jsonl" hooklog="$REPO_ROOT/state/delegate-trouble.jsonl"
    if [[ ! -f "$log" ]] || ! command -v jq >/dev/null 2>&1; then
        na "no state/delegate.jsonl (or no jq)"
        return
    fi
    local since summary sessions
    since=$(( $(date +%s) - 86400 ))
    # Line by line (fromjson?), so one malformed line can't blank the whole summary.
    summary=$(tail -n 2000 "$log" | jq -Rr --argjson s "$since" '
        fromjson? | select(.ts >= $s and .ok == false)
        | "\(.backend): \(.error // "?" | tostring | gsub("\\s+"; " ") | .[0:60])"' 2>/dev/null \
        | sort | uniq -c | sort -rn | sed -E 's/^ *([0-9]+) /\1x /' || true)
    if [[ -z "$summary" ]]; then
        ok "no failed delegate calls"
        return
    fi
    warn "failed delegate calls (state/delegate.jsonl):"
    printf '%s\n' "$summary" | head -n 12 | sed 's/^/        /' >&2
    if [[ -f "$hooklog" ]]; then
        sessions=$(jq -Rr --argjson s "$since" 'fromjson? | select(.ts >= $s and .kind == "backend") | .project' \
            "$hooklog" 2>/dev/null | sort -u | paste -sd, - | sed 's/,/, /g' || true)
        [[ -n "$sessions" ]] && printf '        projects that hit backend failures: %s\n' "$sessions" >&2
    fi
    hint "find the cause (login? container down? quota?); sessions are told to report to this one"
}

# ----- 9k. skills portability: reference current, ~/.agents/skills linked ----
# Warn-only: drift here loses no data, it only makes docs/SKILLS.md or other harnesses stale.
check_skills_portability() {
    step "skills — docs/SKILLS.md current and global-skills linked into ~/.agents/skills + ~/.gemini/skills"
    local py="$REPO_ROOT/.venv/bin/python"; [[ -x "$py" ]] || py=python3
    local rc=0
    "$py" "$REPO_ROOT/scripts/gen-skills-reference.py" --check 2>/dev/null || rc=$?
    if (( rc == 0 )); then
        ok "docs/SKILLS.md is current"
    elif (( rc == 2 )); then
        warn "skills reference not checked: pyyaml missing for $py"
        hint "run: bash $REPO_ROOT/install.sh (rebuilds the stack venv)"
    else
        warn "docs/SKILLS.md is stale"
        hint "run: $py $REPO_ROOT/scripts/gen-skills-reference.py"
    fi
    local dest missing skill_dir
    for dest in "$HOME/.agents/skills" "$HOME/.gemini/skills"; do
        missing=0
        for skill_dir in "$REPO_ROOT/global-skills"/*/; do
            [[ -e "$dest/$(basename "$skill_dir")" ]] || missing=$((missing + 1))
        done
        if (( missing == 0 )); then
            ok "all global skills visible in $dest"
        else
            warn "$missing global skill(s) missing from $dest"
            hint "run: bash $REPO_ROOT/scripts/skill-link.sh link"
        fi
    done
}

# ----- 9l. embedding model downloaded + canary pinned ----------------------
check_embedding_canary() {
    step "jcodemunch — embedding model + canary"
    local model_dir="$HOME/.code-index/models/all-MiniLM-L6-v2"
    local canary="$HOME/.code-index/embed_canary.json"
    local env_file="$REPO_ROOT/.env"

    # Check model files
    if [[ ! -f "$model_dir/model.onnx" ]]; then
        not_here "embedding model" && return
        bad "ONNX embedding model not downloaded"
        hint "run: $REPO_ROOT/.venv/bin/jcodemunch-mcp download-model"
        record_fail "embedding-model-missing"
        return
    fi
    ok "embedding model present ($model_dir)"

    # Check env var set
    if ! grep -q "^JCODEMUNCH_EMBED_MODEL=" "$env_file" 2>/dev/null; then
        bad "JCODEMUNCH_EMBED_MODEL not set in .env"
        hint "add: JCODEMUNCH_EMBED_MODEL=all-MiniLM-L6-v2 to $env_file"
        record_fail "embedding-env-not-set"
        return
    fi
    ok "JCODEMUNCH_EMBED_MODEL set in .env"

    # Check canary pinned
    if [[ ! -f "$canary" ]]; then
        bad "embedding canary not pinned — semantic drift detection inactive"
        hint "run: bash $REPO_ROOT/scripts/pin-canary.sh"
        record_fail "embedding-canary-not-pinned"
        return
    fi
    ok "embedding canary pinned ($(wc -c < "$canary" | tr -d ' ') bytes)"
}

# ----- 9k. auto-maintain crons registered ----------------------------------
check_auto_maintain_cron() {
    step "scheduled jobs — auto-maintain jobs registered"
    local tab
    tab="$(scheduled_jobs)"
    local missing=()
    # See check_crons: pipefail + grep -q on large input reports false misses.
    for label in uncle-j-auto-maintain uncle-j-jcodemunch-reindex uncle-j-jdocmunch-reindex; do
        if [[ "$tab" == *"$label"* ]]; then
            ok "job: $label"
        else
            missing+=("$label")
        fi
    done
    if [[ "${#missing[@]}" -gt 0 ]]; then
        not_here "jobs ${missing[*]}" && return
        for m in "${missing[@]}"; do
            bad "job missing: $m"
        done
        if [ "$PLATFORM" = "windows" ]; then
            hint "run: bash $REPO_ROOT/scripts/win/schedule-tasks.sh   (registers Task Scheduler jobs)"
        else
            hint "run: bash $REPO_ROOT/install.sh   (re-registers crons)"
        fi
        record_fail "cron-missing(${missing[0]})"
    fi
}

# ===== full-mode extras =====================================================
# ----- 9. Stop hook wiring: direct invocation writes a log line ------------
check_smoke_hook() {
    step "smoke — stop hook writes to langfuse_hook.log"
    local log="$HOME/.claude/state/langfuse_hook.log"
    local hook="$HOME/.claude/hooks/langfuse_hook.py"
    local py="$REPO_ROOT/.venv/bin/python"
    local settings="$HOME/.claude/settings.json"
    local before after delta
    # We invoke the hook directly rather than via `claude -p`: the CLI's
    # print mode does not fire Stop hooks, so a nested session produces no
    # log line regardless of wait time. Direct invocation exercises the same
    # wiring the harness uses: venv python, hook script, env from settings,
    # Langfuse SDK, log write.
    before="$(wc -l < "$log" 2>/dev/null || echo 0)"
    env \
        LANGFUSE_PUBLIC_KEY="$(python3 -c 'import json,os; print(json.load(open(os.path.expanduser("~/.claude/settings.json")))["env"].get("LANGFUSE_PUBLIC_KEY",""))' 2>/dev/null)" \
        LANGFUSE_SECRET_KEY="$(python3 -c 'import json,os; print(json.load(open(os.path.expanduser("~/.claude/settings.json")))["env"].get("LANGFUSE_SECRET_KEY",""))' 2>/dev/null)" \
        LANGFUSE_HOST="$(python3 -c 'import json,os; print(json.load(open(os.path.expanduser("~/.claude/settings.json")))["env"].get("LANGFUSE_HOST",""))' 2>/dev/null)" \
        TRACE_TO_LANGFUSE=true \
        "$py" "$hook" </dev/null >/dev/null 2>&1 || true
    after="$(wc -l < "$log" 2>/dev/null || echo 0)"
    delta=$((after - before))
    if [ "$delta" -ge 1 ]; then
        ok "log delta = $delta (hook fired)"
    else
        bad "log delta = 0 — hook did not fire"
        hint "check: tail -5 $log ; and: $py -c 'from langfuse import Langfuse' ; and: test -r $hook ; and: grep LANGFUSE_ $settings"
        record_fail "hook-no-fire"
    fi
}

# ----- 10. Langfuse still receives traces (advisory only) ------------------
check_trace_freshness() {
    step "Langfuse — traces still arrive"
    local out
    out=$(python3 "$REPO_ROOT/scripts/check_trace_freshness.py" 2>&1) || out="WARN couldn't check: $(tail -n1 <<<"$out" | cut -c1-120)"
    case "$out" in
        "OK "*) ok "${out#OK }" ;;
        "NA "*) na "${out#NA }" ;;
        *) out=${out#WARN }; warn "${out:-the trace check said nothing}"
           hint "read the end of ~/.claude/state/langfuse_hook.log" ;;
    esac
}

# ----- 9m. jcodemunch-watch inotify daemon active --------------------------
check_jcodemunch_watch() {
    step "jcodemunch-watch — inotify reindex daemon active"
    # Only the literal "active" is OK. "inactive"/"failed" = a silently-died daemon
    # (out-of-band edits stop auto-reindexing). Anything else (empty output, a
    # "Failed to connect to bus" error under a cron context with no user DBUS) is
    # NOT a failure — warn and skip, so cron healthchecks don't spam false fails.
    local state
    state="$(systemctl --user is-active jcodemunch-watch 2>/dev/null || true)"
    case "$state" in
        active)
            ok "jcodemunch-watch.service active"
            ;;
        inactive|failed)
            bad "jcodemunch-watch.service is $state — out-of-band edits won't auto-reindex"
            # watch-install (re)writes the unit; a bare `enable --now` fails when it was never installed.
            hint "run: $REPO_ROOT/.venv/bin/jcodemunch-mcp watch-install"
            record_fail "jcodemunch-watch-$state"
            ;;
        *)
            warn "jcodemunch-watch state indeterminate ('${state:-no user systemd bus}') — skipping (cron context?)"
            ;;
    esac
}

# ----- 9m-1. munch processes older than the installed package (version skew) --
# An upgrade (`uv sync`, auto-maintain) replaces the package on disk, but a running
# watcher or MCP server keeps the old code in memory. A newer writer with an older
# reader is how sqlite_future_version broke every query (2026-07-06). This compares
# each process's start time with the package's dist-info mtime. Warn only: another
# session's server isn't this session's to restart.

# Reads "pid start_epoch" lines; prints the PIDs that started before $1.
stale_pids_since() {
    local since="$1" pid start
    while read -r pid start; do
        [[ -n "$pid" && -n "$start" && "$start" -lt "$since" ]] && printf '%s\n' "$pid"
    done
    return 0
}

check_munch_process_skew() {
    step "jcodemunch/jdocmunch — running processes match the installed version"
    if ! command -v systemctl >/dev/null 2>&1 || ! ps -o etimes= -p $$ >/dev/null 2>&1; then
        na "no systemctl or ps etimes on this host — skipped"
        return
    fi
    local now pkg dist installed version pids pid e lines stale kind any=""
    now="$(date +%s)"
    for pkg in jcodemunch jdocmunch; do
        dist="$(ls -d "$REPO_ROOT"/.venv/lib/python*/site-packages/"${pkg}"_mcp-*.dist-info 2>/dev/null | head -1)"
        [[ -n "$dist" ]] || continue
        installed="$(stat -c %Y "$dist")"
        version="${dist##*_mcp-}"; version="${version%.dist-info}"
        pids="$(pgrep -af "${pkg}[-_]mcp" 2>/dev/null | grep -F "$REPO_ROOT/.venv/" | awk '{print $1}' || true)"
        lines=""
        for pid in $pids; do
            e="$(ps -o etimes= -p "$pid" 2>/dev/null | tr -d ' ')"
            [[ -n "$e" ]] && lines+="$pid $((now - e))"$'\n'
        done
        stale="$(printf '%s' "$lines" | stale_pids_since "$installed")"
        for pid in $stale; do
            any=1
            e="$(ps -o etimes= -p "$pid" 2>/dev/null | tr -d ' ')"
            if ps -o args= -p "$pid" 2>/dev/null | grep -q 'watch'; then kind=watcher; else kind="MCP server"; fi
            warn "$pkg $version installed $(( (now - installed) / 3600 ))h ago; $kind PID $pid started $(( ${e:-0} / 3600 ))h ago and runs older code"
            if [[ "$kind" == watcher ]]; then
                hint "run: systemctl --user restart ${pkg}-watch"
            else
                hint "restart the Claude Code session that owns PID $pid"
            fi
        done
    done
    [[ -n "$any" ]] || ok "every running jcodemunch/jdocmunch process started after its package was installed"
}

# ----- 9m-2. jdocmunch doc watcher indexes local-only corpora offline -------
# Closes the gap SECURITY.md documents but nothing enforced: the cron path's
# LOCAL_ONLY_REPOS allowlist is in-repo and reviewable, but the WATCHER path
# depends on a systemd drop-in living outside this repo that no installer
# restores and no check read. Delete the drop-in and use_ai_summaries returns to
# its default of True for a personal-context corpus — with no log line and no
# prompt, which is the one failure mode the allowlist exists to prevent.
#
# Asserts the EFFECTIVE ExecStart, not the drop-in file. When upstream adds
# --no-ai-summaries passthrough to `watch-install` the drop-in is retired and the
# flag comes from the unit instead; that must pass, not fail. Checking for the
# file would have gone red exactly when the situation improved.
check_jdocmunch_watch_posture() {
    # No watcher on this machine — not applicable, not a failure.
    systemctl --user cat jdocmunch-watch.service >/dev/null 2>&1 || return 0

    step "jdocmunch-watch — summaries off (local-only corpora stay offline)"
    local exec_start
    exec_start="$(systemctl --user show jdocmunch-watch.service -p ExecStart 2>/dev/null || true)"

    if [ -z "$exec_start" ] || [ "$exec_start" = "ExecStart=" ]; then
        # No user systemd bus (cron context) or unit not loaded. Same posture as
        # check_jcodemunch_watch: indeterminate is not a failure.
        warn "jdocmunch-watch ExecStart indeterminate — skipping (cron context?)"
        return
    fi

    if printf '%s' "$exec_start" | grep -q -- '--no-ai-summaries'; then
        ok "jdocmunch-watch runs with --no-ai-summaries"
    else
        bad "jdocmunch-watch ExecStart has no --no-ai-summaries — a watcher reindex would send local-only corpora to a remote summarizer"
        hint "run: bash $REPO_ROOT/install-reliability.sh   # or restore ~/.config/systemd/user/jdocmunch-watch.service.d/override.conf, then: systemctl --user daemon-reload && systemctl --user restart jdocmunch-watch"
        record_fail "jdocmunch-watch-summaries-on"
    fi
}

# ----- 9n. memweave memory index fresh -------------------------------------
check_memweave_fresh() {
    step "memweave — memory index fresh (<48h)"
    local idx="$HOME/.uncle-j-memory/.memweave/index.sqlite"
    if [[ ! -f "$idx" ]]; then
        not_here "memweave index" && return
        bad "memweave index missing ($idx) — prior-art search is blind"
        hint "run: bash $REPO_ROOT/scripts/memweave/sync_memory.sh --all"
        record_fail "memweave-index-missing"
        return
    fi
    local mtime wal_mtime now age_h
    mtime="$(stat -c %Y "$idx" 2>/dev/null || echo 0)"
    # In WAL mode (2026-12-06) new writes land in index.sqlite-wal until a checkpoint, so the main file's mtime can
    # lag: the newer of the two is when the index last changed.
    wal_mtime="$(stat -c %Y "$idx-wal" 2>/dev/null || echo 0)"
    (( wal_mtime > mtime )) && mtime=$wal_mtime
    now="$(date +%s)"
    age_h=$(( (now - mtime) / 3600 ))
    if (( age_h <= 48 )); then
        ok "memweave index fresh (${age_h}h old)"
    elif feature_disabled "uncle-j-memweave-sync"; then
        na "memweave index ${age_h}h old; its sync is disabled on this host (state/disabled-features)"
    else
        bad "memweave index stale (${age_h}h old, >48h) — nightly sync may have stopped"
        hint "run: bash $REPO_ROOT/scripts/memweave/sync_memory.sh --all"
        record_fail "memweave-index-stale"
    fi
}

# ----- 9n-1. ask_local settings: where the server's backend comes from --------
# The server reads each ASK_LOCAL_* key from its process env (the `claude mcp add
# -e` registration), then config/ask_local.env, then a default. This mirrors that
# order with grep alone — no python, so it runs in Git Bash too. Only ask_local
# uses ASK_LOCAL_* keys, so a match anywhere in ~/.claude.json is its env.
ASK_LOCAL_CONFIG_FILE="$REPO_ROOT/config/ask_local.env"

ask_local_registered_env() {
    grep -o "\"$1\": *\"[^\"]*\"" "$HOME/.claude.json" 2>/dev/null | head -1 \
        | sed -E 's/.*: *"(.*)"$/\1/'
}

ask_local_file_setting() {
    grep -E "^[[:space:]]*$1[[:space:]]*=" "$ASK_LOCAL_CONFIG_FILE" 2>/dev/null | tail -1 \
        | cut -d= -f2- | sed -E "s/^[[:space:]]*//; s/[[:space:]]*\$//; s/^[\"']//; s/[\"']\$//"
}

# Effective value of an ASK_LOCAL_* key, as the server would see it.
ask_local_setting() {
    local v
    v="$(ask_local_registered_env "$1")"
    [[ -n "$v" ]] || v="$(ask_local_file_setting "$1")"
    printf '%s' "${v:-$2}"
}

check_ask_local_config() {
    step "ask_local — settings source"
    if ! grep -q '"ask_local"' "$HOME/.claude.json" 2>/dev/null; then
        na "ask_local not registered on this host"
        return
    fi
    local backend
    backend="$(ask_local_setting ASK_LOCAL_BACKEND ollama)"
    if [[ "$backend" != "ollama" && "$backend" != "openai" ]]; then
        bad "ASK_LOCAL_BACKEND=$backend — the server refuses to start (ollama | openai)"
        hint "fix ASK_LOCAL_BACKEND in $ASK_LOCAL_CONFIG_FILE"
        record_fail "ask-local-bad-backend"
        return
    fi
    local key reg file in_reg="" differs=""
    for key in ASK_LOCAL_BACKEND ASK_LOCAL_URL ASK_LOCAL_MODEL ASK_LOCAL_TIMEOUT ASK_LOCAL_LOG; do
        reg="$(ask_local_registered_env "$key")"
        [[ -n "$reg" ]] || continue
        in_reg+=" $key"
        file="$(ask_local_file_setting "$key")"
        [[ "$reg" == "$file" ]] || differs+=" $key"
    done
    if [[ -n "$differs" ]]; then
        warn "registration env overrides $ASK_LOCAL_CONFIG_FILE for:$differs — a reinstall drops the registration's values"
        hint "put the values in $ASK_LOCAL_CONFIG_FILE, then re-register ask_local without -e"
    elif [[ -n "$in_reg" ]]; then
        warn "registration env repeats$in_reg — harmless, but drop it so the file is the one source"
    elif [[ -f "$ASK_LOCAL_CONFIG_FILE" ]]; then
        ok "backend $backend, from $ASK_LOCAL_CONFIG_FILE"
    else
        ok "backend $backend (defaults; no $ASK_LOCAL_CONFIG_FILE)"
    fi
}

# ----- 9n-2. ask_local backend: Ollama answering, default model present ------
# Only meaningful when ask_local is registered. A STOPPED container is a choice
# (William stops it to free VRAM for other GPU work) and is reported, not failed —
# failing it would alert on every deliberate stop. A missing container, or a
# running one whose API does not answer, is a real fault.
_gpu_status=
_gpu_ready() {
    if [[ -n ${_gpu_status:-} ]]; then
        return "$_gpu_status"
    fi
    _gpu_status=1
    if ! has_nvidia_display; then
        na "no NVIDIA hardware detected — skipping GPU service"
        return 1
    fi
    if ! nvidia-smi >/dev/null 2>&1; then
        bad "NVIDIA hardware detected but nvidia-smi failed"
        hint "Install or repair the NVIDIA driver and verify with nvidia-smi"
        record_fail "nvidia-driver"
        return 1
    fi
    _gpu_status=0
}

check_ask_local_backend() {
    step "ask_local — Ollama backend"
    _gpu_ready || return 0
    if ! grep -q '"ask_local"' "$HOME/.claude.json" 2>/dev/null; then
        na "ask_local not registered on this host"
        return
    fi
    if [[ "$(ask_local_setting ASK_LOCAL_BACKEND ollama)" != "ollama" ]]; then
        na "ask_local uses the openai backend here — Ollama not needed"
        return
    fi
    local url model
    url="$(ask_local_setting ASK_LOCAL_URL http://127.0.0.1:11434)"
    model="$(ask_local_setting ASK_LOCAL_MODEL qwen3.5:9b)"
    local running
    # Not `$(… || echo missing)`: on a missing container docker inspect still prints a
    # blank line to stdout, yielding "\nmissing", which never equals "missing".
    running="$(docker inspect -f '{{.State.Running}}' ollama 2>/dev/null)" || running=missing
    if [[ "$running" == "false" ]]; then
        na "ollama container stopped — ask_local calls return ollama_unreachable until started"
        return
    fi
    # A just-started container answers only after GPU discovery (~5 s measured), so a
    # running-but-silent API gets a few retries before it counts as down.
    local version="" i
    for i in 1 2 3 4; do
        version="$(curl -sf --max-time 2 "$url/api/version" 2>/dev/null)" && break
        [[ "$running" == "true" && $i -lt 4 ]] || break
        sleep 2
    done
    if [[ -z "$version" ]]; then
        if [[ "$running" == "missing" ]]; then
            not_here "ollama container" && return
            bad "ask_local registered but no ollama container exists"
        else
            bad "ollama container running but $url/api/version does not answer"
        fi
        hint "run: bash $REPO_ROOT/scripts/ask-local-up.sh"
        record_fail "ask-local-ollama-down"
        return
    fi
    if curl -sf --max-time 2 "$url/api/tags" 2>/dev/null | grep -qF "\"name\":\"$model\""; then
        ok "ollama $(printf '%s' "$version" | grep -o '[0-9][0-9.]*' | head -1) up; default model $model present"
    else
        bad "ollama up but default model $model is not pulled"
        hint "run: bash $REPO_ROOT/scripts/ask-local-up.sh"
        record_fail "ask-local-model-missing"
    fi
}

# ----- 9n-3. ask_local openai backend: llama-heretic answering -------------
# Opt-in per host (docker/llama-heretic/compose.yaml): no container is n/a, unless
# this host's ask_local uses the openai backend, where it's a real fault.
check_llama_heretic_backend() {
    step "ask_local — llama-heretic backend"
    _gpu_ready || return 0
    local running render_status command
    if grep -Eq '^[[:space:]]*-.*--sleep-idle-seconds' \
            "$REPO_ROOT/docker/llama-heretic/compose.yaml"; then
        warn "Heretic compose enables idle sleep"
    fi
    command="$(docker inspect -f '{{json .Config.Cmd}}' llama-heretic 2>/dev/null)" || command=
    if [[ "$command" == *--sleep-idle-seconds* ]]; then
        warn "deployed llama-heretic has an idle sleep flag"
    fi
    if ! render_status="$(timeout 250 python3 "$REPO_ROOT/scripts/render_gpu.py" 2>&1)"; then
        warn "Heretic render recovery failed: $render_status"
    elif [[ "$render_status" == "render active" ]]; then
        na "Heretic parked for a ComfyUI render"
        return
    elif [[ -n "$render_status" ]]; then
        warn "$render_status"
    fi
    running="$(docker inspect -f '{{.State.Running}}' llama-heretic 2>/dev/null)" || running=missing
    if [[ "$running" == "missing" ]]; then
        if grep -q '"ask_local"' "$HOME/.claude.json" 2>/dev/null \
                && [[ "$(ask_local_setting ASK_LOCAL_BACKEND ollama)" == "openai" ]]; then
            bad "ask_local uses the openai backend but no llama-heretic container exists"
            hint "run: bash $REPO_ROOT/scripts/ask-local-up.sh"
            record_fail "ask-local-heretic-missing"
        else
            na "no llama-heretic container on this host"
        fi
        return
    fi
    if [[ "$running" == "false" ]] && command -v freeplay >/dev/null && freeplay active 2>/dev/null; then
        # heretic.sh refuses to start it during a session, so don't advise `heretic up`.
        warn "llama-heretic stopped for a game session (freeplay status); when done: just game restore"
        return
    fi
    if [[ "$running" == "false" ]]; then
        warn "llama-heretic stopped with no active render; run: just heretic up -d"
        return
    fi
    if curl -sf --max-time 3 http://127.0.0.1:8090/health >/dev/null 2>&1; then
        ok "llama-heretic up on 127.0.0.1:8090"
    else
        bad "llama-heretic running but 127.0.0.1:8090/health does not answer (still loading?)"
        hint "run: docker logs --tail 20 llama-heretic"
        record_fail "ask-local-heretic-down"
    fi
}

# ----- 9n-4. freeplay game session age -------------------------------------
# Warn, never fail: an open game session can keep GPU services down for days.
check_freeplay_session_age() {
    step "freeplay — game session age"
    local out rc
    out=$(bash "$REPO_ROOT/scripts/check-freeplay-session-age.sh" 2>/dev/null)
    rc=$?
    if [[ $rc -eq 1 ]]; then
        warn "${out#OLD }"
        hint "when the game is over: freeplay restore"
    elif [[ "$out" == SKIP* ]]; then
        na "freeplay not installed"
    else
        ok "${out#OK }"
    fi
}

# A GPU container that lost the GPU, or Ollama running a model on CPU, puts the model in
# host RAM: on 2026-11-24 that froze dma64. scripts/gpu_watch.py does the probing (and runs
# from cron every 5 min); here it only reports. No GPU on the host is not applicable.
check_gpu_containers() {
    step "GPU containers — on the GPU, not CPU"
    _gpu_ready || return 0
    local out rc=0
    out="$(python3 "$REPO_ROOT/scripts/gpu_watch.py" --check 2>&1)" || rc=$?
    case "$rc" in
        0)
            if grep -q 'no NVIDIA GPU' <<<"$out"; then na "no NVIDIA GPU on this host"
            else ok "GPU containers see the GPU; no model on CPU"; fi
            while read -r _ note; do warn "$note"; done < <(grep '^NOTE ' <<<"$out")
            ;;
        1)
            if ! grep -q '^PROBLEM ' <<<"$out"; then
                # Exit 1 with no PROBLEM line is a crash (Python exits 1 on a traceback).
                warn "GPU check crashed: $(tail -1 <<<"$out" | cut -c1-120)"
                return
            fi
            while read -r _ p; do bad "$p"; done < <(grep '^PROBLEM ' <<<"$out")
            # Plain text, not "run:": the fix names a container, and gpu-watch never restarts.
            hint "docker restart the container named above, then re-check: python3 $REPO_ROOT/scripts/gpu_watch.py"
            record_fail "gpu-container-off-gpu"
            ;;
        *)
            warn "GPU check couldn't run (docker down?): ${out:0:120}"
            ;;
    esac
}

# ----- 9o2. wheelhouse: offline copies of the venvs (>10 days = cron failing) ----
check_wheelhouse() {
    step "wheelhouse — offline copies of the venvs"
    if feature_disabled "uncle-j-wheelhouse"; then
        na "disabled on this host (state/disabled-features)"
        return
    fi
    local v f age_d
    for v in .venv .venv-memweave; do
        f="$REPO_ROOT/state/wheelhouse/$v/built-at"
        if [[ ! -f "$f" ]]; then
            warn "no offline copy of $v yet"
            hint "run: just wheelhouse cron"
            continue
        fi
        # A copy counts once it has rebuilt the venv offline; each build starts without that proof.
        f="${f%built-at}verified-at"
        if [[ ! -f "$f" ]]; then
            warn "offline copy of $v is built but not proven: no offline rebuild of it has passed"
            hint "check: tail -20 $REPO_ROOT/state/wheelhouse.log ; prove: just wheelhouse verify"
            continue
        fi
        age_d=$(( ($(date +%s) - $(stat -c %Y "$f")) / 86400 ))
        if (( age_d <= 10 )); then
            ok "offline copy of $v rebuilt it offline ${age_d}d ago"
        else
            warn "offline copy of $v was last proven ${age_d}d ago (>10) — weekly cron likely failing"
            hint "check: tail -20 $REPO_ROOT/state/wheelhouse.log ; fix: just wheelhouse cron"
        fi
    done
}

# ----- 9o. dreaming last-run freshness (>36h = cron failing) ---------------
check_dreaming_runtime() {
    step "dreaming — runtime health (last-run freshness)"
    local last_run="$REPO_ROOT/state/dreaming-last-run.txt"
    local log="$REPO_ROOT/state/dreaming.log"

    if [[ ! -f "$last_run" ]]; then
        warn "dreaming-last-run.txt missing — dreaming has never completed (normal on fresh install)"
        return
    fi

    local mtime now age_h
    mtime="$(stat -c %Y "$last_run" 2>/dev/null || echo 0)"
    now="$(date +%s)"
    age_h=$(( (now - mtime) / 3600 ))

    if (( age_h <= 36 )); then
        ok "dreaming last completed ${age_h}h ago"
    else
        bad "dreaming last-run is ${age_h}h stale (>36h) — cron likely failing"
        if [[ -f "$log" ]]; then
            local clues
            clues="$(tail -30 "$log" | grep '!!' || true)"
            if [[ -n "$clues" ]]; then
                printf '%s\n' "$clues" | head -3 | while IFS= read -r line; do
                    printf '        %s\n' "$line" >&2
                done
            fi
        fi
        hint "check: tail -30 $log ; fix: bash $REPO_ROOT/features/dreaming/dream.sh --dry-run"
        record_fail "dreaming-stale(${age_h}h)"
    fi
}

# ----- 9p. auto-maintain: no shell errors in recent log --------------------
check_auto_maintain_runtime() {
    step "auto-maintain — no shell errors in recent log"
    local log="$REPO_ROOT/state/auto-maintain.log"
    if [[ ! -f "$log" ]]; then
        warn "auto-maintain.log missing — auto-maintain has never run"
        return
    fi
    local recent_errors
    recent_errors="$(tail -50 "$log" | grep -E ': line [0-9]+:|bad substitution|syntax error' || true)"
    if [[ -n "$recent_errors" ]]; then
        bad "auto-maintain.log has recent shell error(s):"
        printf '%s\n' "$recent_errors" | head -5 | while IFS= read -r line; do
            printf '        %s\n' "$line" >&2
        done
        hint "check: tail -50 $log"
        record_fail "auto-maintain-errors"
    else
        ok "auto-maintain.log: no recent shell errors"
    fi
}

# ----- permission rules (advisory only) -----
# A deny rule in the wrong form stays in the settings and protects nothing (all 36, until 2026-06-06).
check_permission_rules() {
    step "Permission rules"
    local out line
    if ! out=$(python3 "$REPO_ROOT/scripts/check_permission_rules.py" 2>&1); then
        warn "couldn't check the permission rules: $(tail -n1 <<<"$out" | cut -c1-120)"
        return
    fi
    if [ "$(wc -l <<<"$out")" -eq 1 ]; then
        ok "all ${out#RULES } deny and ask rules have a form Claude Code can use"
        return
    fi
    while IFS= read -r line; do
        case "$line" in
            "BAD "*) warn "ignored, so it protects nothing: ${line#BAD }" ;;
            "UNREAD "*) warn "couldn't read the permissions in ${line#UNREAD }" ;;
            "RULES "*) ;;
            *) warn "the permission check also said: ${line:0:120}" ;;
        esac
    done <<<"$out"
    hint "write a rule as Tool or Tool(what), for example Edit(~/.bashrc)"
}

# ----- repo scout: nightly run is alive (only once its cron is installed) -----
# Warn, never fail: a missed night (machine asleep at 04:15) loses one digest, not data.
check_repo_scout() {
    step "repo scout — nightly run"
    if feature_disabled "uncle-j-repo-scout"; then
        na "disabled on this host (state/disabled-features)"
        return
    fi
    if [[ "$(scheduled_jobs)" != *uncle-j-repo-scout* ]]; then
        ok "repo scout cron not installed (skipped)"
        return
    fi
    # A finished run ends with "[YYYY-MM-DD HH:MM:SS] run done" (scripts/scout/run.py).
    # The log's mtime proved nothing: a crash, a lock skip or a dry run all touch it.
    local log="$REPO_ROOT/state/scout.log" last_done age
    last_done=$(grep -E '^\[[0-9-]+ [0-9:]+\] run done$' "$log" 2>/dev/null | tail -n 1 | cut -c2-20)
    age=$(python3 -c 'import datetime,sys
try: print(int((datetime.datetime.now()-datetime.datetime.strptime(sys.argv[1],"%Y-%m-%d %H:%M:%S")).total_seconds()))
except ValueError: print(-1)' "$last_done" 2>/dev/null)
    if [[ "${age:--1}" =~ ^[0-9]+$ ]] && [ "$age" -le 129600 ]; then
        ok "repo scout finished a run in the last 36 h"
    else
        warn "repo scout cron installed but no finished run (\"run done\") in 36 h"
        hint "check: tail $log; run by hand: just scout --dry-run"
    fi
}

# ----- the agent account's cron jobs: their logs aren't readable from here, their heartbeat is -----
# A stale file fails, because only a fail is sent to Telegram, and this account's 07:00 job sends
# it without the gateway. Written by scripts/lib/heartbeat.py.
check_agent_heartbeats() {
    local dir="${UJ_HEARTBEAT_DIR:-/srv/agent-outbox/heartbeat}" job limit age status up
    [ -d "$(dirname "$dir")" ] || return 0     # no worker account on this host
    step "agent account — scout and Telegram gateway alive"
    if [ ! -d "$dir" ]; then
        warn "no heartbeat folder: nobody is told when the scout or the Telegram gateway stops"
        hint "as the agent account: (umask 022; mkdir $dir)"
        return
    fi
    up=$(cut -d. -f1 "${UJ_UPTIME_FILE:-/proc/uptime}" 2>/dev/null) || up=""
    if [ "${up:-9999}" -lt 600 ]; then
        ok "machine started under 10 minutes ago: not judged yet"
        return
    fi
    while read -r job limit; do
        if [ ! -f "$dir/$job" ]; then
            warn "$job has not reported yet"
            hint "it writes $dir/$job after its next good run"
            continue
        fi
        status=$(head -c 200 "$dir/$job" | head -n 1)
        age=$(( ($(date +%s) - $(date -r "$dir/$job" +%s)) / 60 ))
        if [ "$status" = off ]; then
            ok "$job is switched off"
        elif [ "$age" -gt "$limit" ]; then
            bad "$job: no run for $age minutes (limit $limit)"
            hint "check its log in the agent account's checkout"
            record_fail "agent-heartbeat-$job"
        elif [ "$status" != ok ]; then
            warn "$job: ${status:-empty heartbeat}"
        else
            ok "$job reported $age minutes ago"
        fi
    done <<< $'repo-scout 2880\ntelegram-gateway 30'
}

# ----- GPU mode: mtw2 mode left on keeps Klarheit's timers off, and each missed slot is lost -----
# Warn, never fail: the mode is a choice, but one easy to forget.
check_gpu_mode() {
    local state="$REPO_ROOT/state/gpu-mode"
    [ "$(cat "$state" 2>/dev/null)" = mtw2 ] || return 0
    step "GPU mode — Klarheit timers"
    warn "GPU mode is mtw2 since $(date -r "$state" '+%F %H:%M'): Klarheit's timers are off and its slots are being lost"
    hint "when mtw2 is done: just gpu shared"
}

# ----- cron catch-up: jobs missed while the machine was off got run at boot -----
# Warn, never fail: a failed catch-up job still gets its normal cron run next night.
check_cron_catchup() {
    step "cron catch-up — missed jobs run at boot"
    # The script's name counts too: the agent account's own lines carry no tag.
    if ! grep -qE 'uncle-j-cron-catchup|cron_catchup\.py' <<< "$(crontab -l 2>/dev/null)"; then
        warn "cron catch-up not installed: jobs due while the machine is off never run"
        hint "fix: bash $REPO_ROOT/features/cron-catchup/install.sh"
        return
    fi
    local state="$REPO_ROOT/state/cron-catchup.json"
    [ -f "$state" ] || { ok "cron catch-up installed (no boot caught up yet)"; return; }
    local failed
    failed=$(python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1])).get("failed", [])))' \
        "$state" 2>/dev/null) || { warn "cron catch-up state unreadable: $state"; return; }
    if [ -n "$failed" ]; then
        warn "cron catch-up: failed at last boot: $failed"
        hint "check: tail $REPO_ROOT/state/cron-catchup.log and each job's own log"
    else
        ok "cron catch-up: last boot clean"
    fi
}

# ----- audits that stopped running: each alerts when it finds something, so silence looks like "all fine" -----
# Each line: cron tag, off switch, the file its every finished run writes, days it may be old. A missed night is normal
# (the machine was off); in the first hour after a boot the catch-up may still be at work, so it's only a warning then.
# A .log here must start the line of every finished run with its date. Its change time says nothing: cron sends errors to
# the same file, so a script that is gone or broken keeps it fresh. Just after a rotation the last run is in the archive.
check_audit_runs() {
    local jobs tag switch file days age_d up last old seen=0 late=0
    jobs="$(crontab -l 2>/dev/null)"
    up="${HEALTHCHECK_UPTIME_S:-$(cut -d. -f1 /proc/uptime 2>/dev/null || echo 999999)}"   # the variable is for tests
    step "audits — the last run of each is recent"
    while read -r tag switch file days; do
        feature_disabled "$switch" && continue
        file="$REPO_ROOT/state/$file"
        if ! grep -qE "^[^#].*# $tag\$" <<< "$jobs"; then
            [ -f "$file" ] || continue   # never set up on this host
            warn "$tag ran on this host before, but has no cron line now"
            hint "put it back with its script's --install-cron, or add '$switch' to state/disabled-features"
            late=1
            continue
        fi
        seen=$((seen + 1))
        if [ ! -f "$file" ]; then
            warn "$tag has a cron line and no finished run yet ($file)"
            late=1
            continue
        fi
        if [[ "$file" == *.log ]]; then
            old="$(printf '%s\n' "$file".[0-9]*.gz | tail -n 1)"   # the newest archive, or the pattern itself
            last="$( { [ ! -f "$old" ] || gzip -dc "$old" 2>/dev/null; cat "$file"; } \
                | grep -aE '^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}' \
                | grep -avE '^[^ T]+[ T][^ ]+ another .*(lock|running)' | tail -n 1)"   # skipped, not finished
            last="${last:+$(date -d "${last:0:19}" +%s 2>/dev/null)}"
            if [ -z "$last" ]; then
                warn "$tag has a cron line, but its log names no finished run ($file)"
                late=1
                continue
            fi
        else
            last="$(stat -c %Y "$file")"
        fi
        age_d=$(( ($(date +%s) - last) / 86400 ))
        (( age_d > days )) || continue
        late=1
        if (( up < 3600 )); then
            warn "$tag last finished ${age_d} days ago; the PC started less than an hour ago, so it may still run"
        else
            bad "$tag last finished ${age_d} days ago (limit $days): it finds nothing because it doesn't run"
            hint "check: crontab -l | grep $tag ; its own log is in $REPO_ROOT/state"
            record_fail "audit-stopped-$tag"
        fi
    done <<'AUDITS'
qf-drift-audit qf-drift-audit qf-drift-audit.log 3
qf-break-glass-audit qf-break-glass-audit qf-break-glass-audit.log 3
qf-rate-limits qf-rate-limits qf-rate-limits/latest.json 3
qf-public-mirror-push public-mirror-push public-mirror.log 3
qf-weekly-digest qf-weekly-digest qf-weekly-digest/latest.md 9
AUDITS
    (( late )) || ok "$seen audit job(s) on this host, each finished in time"
}

# ----- state folders: a log or folder that grows and that no rotation rule covers -----
# The tests see the names the code spells out; this looks at the disk, so a name built at run time is seen too.
check_state_uncovered() {
    step "state folders — big files no rotation rule covers"
    local out rc=0 count
    out=$(python3 "$REPO_ROOT/scripts/rotate_state.py" --uncovered 2>&1) || rc=$?
    if [ "$rc" -ne 0 ]; then
        warn "state folders: the size report failed: $(tail -n 1 <<< "$out")"
        hint "see it all: python3 $REPO_ROOT/scripts/rotate_state.py --uncovered"
    elif [ -n "$out" ]; then
        count=$(wc -l <<< "$out")
        warn "state folders: $count big and not covered by a rule: $(head -n 3 <<< "$out" | paste -sd ';')"
        hint "add a rule, or '# exempt <path>: <reason>', to config/state-rotation.txt; full list: python3 $REPO_ROOT/scripts/rotate_state.py --uncovered"
    else
        ok "state folders: every big file has a rotation rule or a written exemption"
    fi
}

# ----- 125B revisit: a reminder, not a health problem (2026-11-04) -----------------
# Silent until the machine has >= 120 GiB RAM; then one warning naming
# docs/research-later.md. Warn, never fail: the script always exits 0 and is
# guarded here too, so a host without /proc/meminfo is unaffected.
check_ram_revisit() {
    local msg
    msg=$(bash "$REPO_ROOT/scripts/ram_revisit.sh" 2>/dev/null) || true
    [ -n "$msg" ] || return 0
    step "local 125B revisit"
    warn "$msg"
}

# ----- login PATH: does a fresh login shell put ~/.local/bin on PATH? --------
# verify.sh adds ~/.local/bin to PATH itself, so it can't see a host whose login shell never does. On 2026-12-01
# tc-vmh-02, restored with no ~/.profile, had dcup, uv and claude off PATH in every new terminal (hand-back bug 6).
# A clean environment (env -i), so this session's PATH doesn't hide the gap. Under a timeout, with no stdin, so a
# slow or chatty profile can't stall health. Advisory only.
check_login_path() {
    step "login PATH"
    if [ "$PLATFORM" = "windows" ]; then
        na "login PATH: not checked on Windows"
        return
    fi
    local out
    out=$(env -i HOME="$HOME" USER="${USER:-}" PATH=/usr/local/bin:/usr/bin:/bin \
          timeout 5 bash -lc 'case ":$PATH:" in *":$HOME/.local/bin:"*) echo LOGINPATH=HAS ;; *) echo LOGINPATH=MISSING ;; esac' \
          </dev/null 2>/dev/null | grep -o 'LOGINPATH=[A-Z]*' | tail -n1)
    case "$out" in
        LOGINPATH=HAS) ok "a login shell puts ~/.local/bin on PATH" ;;
        LOGINPATH=MISSING)
            warn "a login shell doesn't put ~/.local/bin on PATH, so dcup, uv and claude aren't found in new terminals"
            hint "no ~/.profile? cp -n /etc/skel/.profile ~/.profile, then open a new terminal" ;;
        *) na "login PATH: couldn't check (bash -l failed or took over 5 s)" ;;
    esac
}

# ----- host drift: per-host checkout state reports (advisory only) -----------
check_host_drift() {
    step "host drift"
    local found=0 f out
    for f in "$REPO_ROOT/state/host-reports/"*.json; do
        [ -f "$f" ] || continue
        found=$((found + 1))
        out=$(python3 -c '
import datetime, json, sys
p = sys.argv[1]
try:
    with open(p, encoding="utf-8") as fh:
        d = json.load(fh)
except Exception as e:
    print(f"WARN {p}: unreadable report ({e})")
    sys.exit(0)
host = d.get("host") or p.rsplit("/", 1)[-1].removesuffix(".json")
behind = d.get("behind")
unpushed = d.get("unpushed") or 0
dirty = d.get("dirty") or 0
t_raw = d.get("time") or ""
reasons = []
if isinstance(behind, int) and behind > 5:
    reasons.append(f"behind={behind}")
if isinstance(unpushed, int) and unpushed > 0:
    reasons.append(f"unpushed={unpushed}")
if isinstance(dirty, int) and dirty > 0:
    reasons.append(f"dirty={dirty}")
changed = d.get("config_drift") or []
if changed:
    reasons.append("config changed: " + ", ".join(map(str, changed)) if isinstance(changed, list) else "config_drift unreadable")
try:
    ts = t_raw.replace("Z", "+00:00")
    dt = datetime.datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    if datetime.datetime.now(datetime.timezone.utc) - dt > datetime.timedelta(days=7):
        reasons.append(f"stale: no report since {dt.date().isoformat()}")
except Exception:
    fallback = t_raw or "?"
    reasons.append(f"stale: no report since {fallback}")
if reasons:
    print(f"WARN {host}: " + ", ".join(reasons))
else:
    branch = d.get("branch") or "?"
    head = d.get("head") or "?"
    b_str = behind if behind is not None else "?"
    print(f"OK {host}: {branch} ({head}), behind={b_str}, unpushed={unpushed}, dirty={dirty}")
' "$f" 2>/dev/null) || out="WARN $f: failed to parse report"
        if [[ "$out" == WARN\ * ]]; then
            warn "${out#WARN }"
        else
            ok "${out#OK }"
        fi
    done
    # A listed host that never answered has no report file, so the loop above can't see it.
    if [ -f "$REPO_ROOT/state/host-collect.json" ]; then
        while IFS= read -r out; do
            [ -n "$out" ] && warn "$out"
        done < <(python3 -c '
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        for name, entry in sorted(json.load(fh).items()):
            if not entry["last_ok"]:
                why = entry["error"] or "no reason recorded"
                since = str(entry["since"])[:10]
                print(f"{name}: listed in config/hosts.txt, no answer since tracking began on {since} ({why}); fix SSH to it or remove the name")
            elif entry.get("same_as"):
                same = entry["same_as"]
                print(f"{name}: SSH to this name reaches {same}, which config/hosts.txt lists too, so {name} itself is not checked; fix its SSH address or remove the name")
except Exception as e:
    print(f"state/host-collect.json: unreadable ({e})")
' "$REPO_ROOT/state/host-collect.json" 2>/dev/null)
    fi
    if [ "$found" -eq 0 ]; then
        na "host drift: no reports (on the main PC, run python3 scripts/host_report.py --fetch --collect)"
    fi
}

# ----- desktop bell: KWin's own bell effect, once turned off, stays off (advisory only) -----
# On 2026-10-25 KWin rang about once a second under a Wine game. Only [Plugins] systembellEnabled=false in kwinrc
# stops it. A missing setting means on, so a reset KDE profile brings the bell back. Many people want the bell, so
# this warns only on a host where it has once been seen off (the marker file). It reads the saved setting, not the sound.
check_kwin_bell() {
    local rc="${XDG_CONFIG_HOME:-$HOME/.config}/kwinrc" seen="$REPO_ROOT/state/kwin-bell-off" value
    if ! pgrep -u "$(id -u)" -x 'kwin_(x11|wayland)' >/dev/null 2>&1; then
        return 0
    fi
    step "desktop bell"
    # KDE adds [$i] to a group or key an administrator has locked; a hand-edited file may have spaces or CRLF.
    value=$(awk -F= '{ gsub(/[ \t\r]|\[\$i\]/, "") } /^\[/ { on = ($0 == "[Plugins]"); next }
                     on && $1 == "systembellEnabled" { v = tolower($2) } END { print v }' "$rc" 2>/dev/null) || true
    if [ "$value" = "false" ]; then
        ok "desktop bell: off in kwinrc"
        [ -e "$seen" ] || { : > "$seen"; } 2>/dev/null \
            || hint "couldn't write $seen, so a bell that comes back won't be reported"
    elif [ -e "$seen" ]; then
        warn "the desktop bell is on again: systembellEnabled is no longer false in $rc"
        hint "turn it off: kwriteconfig6 --file kwinrc --group Plugins --key systembellEnabled false && qdbus6 org.kde.KWin /Effects org.kde.kwin.Effects.unloadEffect systembell"
        hint "or, to keep the bell: rm $seen"
    else
        na "desktop bell: on, and never turned off here"
    fi
}

# ----- /tmp space: inodes run out before bytes do (advisory only) -------------
# On 2026-12-21 old test runs used up every inode of a /tmp with 87% of its bytes free: no session could start a
# command and CI failed in clean-up. The folder count runs only when /tmp is filling up, under a timeout, because
# counting a million files is the slow part. A /tmp on the root volume is skipped: its numbers are the whole disk's.
# A tmpfs /tmp is kept in memory. On 2026-12-27 one held 12 GB of old test folders, half its size, while swap was
# full and the local model ran at a tenth of its speed. So it also warns from TMP_MEM_WARN_GB (8) up.
check_tmp_space() {
    step "/tmp space"
    local target="" inodes="" bytes="" fstype="" used="" gb=0 raw rc top note="" by="file count" unit=" files" secs=1.5
    local -a count=(--inodes)
    read -r target inodes bytes fstype used \
        < <(timeout 2 df -k --output=target,ipcent,pcent,fstype,used /tmp 2>/dev/null | tail -n1)
    if [ "$target" != "/tmp" ]; then
        na "/tmp space: /tmp isn't its own volume here"
        return
    fi
    inodes="${inodes%\%}"; bytes="${bytes%\%}"
    [[ "$inodes" =~ ^[0-9]+$ ]] || inodes=0      # "-": this filesystem has no inode limit
    [[ "$bytes" =~ ^[0-9]+$ ]] || bytes=0
    [ "$fstype" = tmpfs ] && [[ "$used" =~ ^[0-9]+$ ]] && gb=$((used / 1048576))
    if [ "$inodes" -ge 80 ] || [ "$bytes" -ge 80 ]; then
        warn "/tmp is filling up: ${inodes}% of inodes and ${bytes}% of bytes used"
    elif [ "$gb" -ge "${TMP_MEM_WARN_GB:-8}" ]; then
        warn "/tmp holds $gb GB, and here it's kept in memory, so other programs can't use that memory"
        by="size"; unit=" MB"; secs=4; count=(--block-size=1M)
    else
        ok "/tmp: ${inodes}% of inodes and ${bytes}% of bytes used"
        return
    fi
    raw=$(find /tmp -mindepth 1 -maxdepth 1 -type d -print0 2>/dev/null \
          | timeout "$secs" du -x "${count[@]}" -s --files0-from=- 2>/dev/null
          exit "${PIPESTATUS[1]}")   # du's own: find fails too when a folder vanishes while it lists
    rc=$?
    top=$(sort -rn <<<"$raw" | head -n3 | awk -F'\t' -v u="$unit" 'NF > 1 { printf "%s%s (%s%s)", s, $2, $1, u; s = ", " }')
    case "$rc" in
        0) ;;
        124) note=" (stopped counting after $secs s, so a larger one may be missing)" ;;
        *) note=" (folders this account can't read aren't counted)" ;;
    esac
    hint "largest folders by $by: ${top:-none counted}$note"
}

# ----- Docker address ranges: the built-in pools hold 31 networks (advisory only) -----
# On 2026-11-29 the 32nd network couldn't be made and CI failed ("no non-overlapping IPv4 pool"). Some CI jobs leave
# their network behind, so they creep up. Each network takes one range: 172.17-172.31 as /16 (15) and 192.168.0.0/16
# cut in /20 (16). Fewer than 10 free warns, to leave room for several CI jobs at once.
check_docker_networks() {
    step "Docker networks: address ranges left"
    if ! command -v docker >/dev/null 2>&1; then
        na "Docker isn't installed here"
        return
    fi
    local pools rows used left
    if ! pools=$(timeout 5 docker info --format '{{json .DefaultAddressPools}}' 2>/dev/null) \
        || ! rows=$(set -o pipefail
            timeout 5 docker network ls -q --filter driver=bridge 2>/dev/null \
            | timeout 5 xargs -r docker network inspect --format \
                '{{.Name}} {{len .Containers}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' 2>/dev/null); then
        na "couldn't ask Docker for its networks"
        return
    fi
    if [ "$pools" != "null" ] && [ "$pools" != "[]" ]; then
        na "this Docker has its own address pools, so the built-in limit of 31 doesn't apply"
        return
    fi
    used=$(grep -cE ' (172\.(1[7-9]|2[0-9]|3[01])|192\.168)\.' <<<"$rows")
    left=$(grep -cE '^GITEA-ACTIONS-TASK-[^ ]* 0 ' <<<"$rows")
    if (( 31 - used >= 10 )); then
        ok "$used of 31 address ranges used"
        return
    fi
    warn "Docker has $(( used < 31 ? 31 - used : 0 )) of 31 address ranges left; at 0, CI jobs and new containers fail to start"
    if (( left > 0 )); then
        hint "$left are leftovers of finished CI jobs. With no CI job running: docker network ls -q --filter name=GITEA-ACTIONS-TASK | xargs docker network rm"
    else
        # Not --filter dangling=true: Docker 26.1 lists networks in use there too.
        hint "containers on each (0 = none running): docker network ls -q --filter driver=bridge | xargs docker network inspect --format '{{len .Containers}} {{.Name}}' | sort -n"
    fi
}

# ----- hooks switched off (advisory only) -----
# A guard switched off for five minutes and forgotten looks the same as one that has nothing to say.
check_hook_switches() {
    step "Hook off switches"
    local out line
    if ! out=$(python3 "$REPO_ROOT/scripts/hook_switches.py" 2>&1); then
        warn "couldn't check the hook switches: $(tail -n1 <<<"$out" | cut -c1-120)"
        return
    fi
    if [ -z "$out" ]; then
        ok "every hook with an off switch is on"
        return
    fi
    while IFS= read -r line; do
        case "$line" in
            "OFF "*) warn "switched off: ${line#OFF }" ;;
            "STRAY "*) warn "the switch file ${line#STRAY } names no guard, so it switches nothing off" ;;
            "UNWIRED "*) warn "the switch file ${line#UNWIRED } does nothing yet; run: python3 $REPO_ROOT/scripts/upstream_guard_switches.py --apply" ;;
            *) warn "couldn't read ${line#UNREAD }" ;;
        esac
    done <<<"$out"
    hint "switches: docs/discipline-hooks.md, \"Switch one off\"; to turn a hook on again, remove its file or setting"
}

# ===== main =================================================================
# verify.sh is install-time (uvx cache warmup takes ~5s); run it only in
# --full mode. --quick sticks to runtime invariants for a ~6s session-start
# banner.
step "healthcheck mode=$MODE  repo=$REPO_ROOT"
check_mcp_connected
check_jcodemunch_path
check_sqlite_version
check_mcp_timeout
check_langfuse_compose
check_langfuse_api
check_langfuse_sdk
check_skills
check_every_skill_installed
check_skill_compliance
check_agents
check_crons
check_stack_freshness
check_lock_drift
check_main_sync
check_post_merge_hook
check_memory_staleness
check_docmunch_indexed
check_secrets
check_clean_room_wall
check_jcodemunch_index_fresh
check_local_main_unpushed
check_untracked_skills
check_delegate_trouble
check_skills_portability
check_auto_maintain_cron
check_embedding_canary
check_jcodemunch_watch
check_munch_process_skew
check_jdocmunch_watch_posture
check_memweave_fresh
check_ask_local_config
check_ask_local_backend
check_llama_heretic_backend
check_freeplay_session_age
check_gpu_containers
check_dreaming_runtime
check_wheelhouse
check_auto_maintain_runtime
check_permission_rules
check_trace_freshness
check_repo_scout
check_agent_heartbeats
check_cron_catchup
check_audit_runs
check_gpu_mode
check_ram_revisit
check_host_drift
check_login_path
check_tmp_space
check_kwin_bell
check_docker_networks
check_state_uncovered
check_hook_switches
if [ "$MODE" = "full" ]; then
    check_verify
    check_smoke_hook
fi

if [ "$checks_failed" -eq 0 ]; then
    printf '\nHEALTHCHECK: ok\n'
    exit 0
else
    printf '\nHEALTHCHECK: fail (%d) -- %s\n' "$checks_failed" "$first_fail"
    exit 1
fi
