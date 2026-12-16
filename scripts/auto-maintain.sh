#!/usr/bin/env bash
# Nightly maintenance: threshold-based package upgrades, CLAUDE.md sync,
# global-skills drafts for Telegram approval, and a uv.lock PR.
#
# Usage:
#   bash scripts/auto-maintain.sh            # full run
#   bash scripts/auto-maintain.sh --dry-run  # print what would change, no writes
#
# Legacy runs exit 0. Clone-only runs fail on isolation or publication errors.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_ROOT="${QF_AUTO_MAINTAIN_ROOT:-$(cd "$SCRIPT_DIR/.." && pwd)}"
CLAUDE_BIN="${CLAUDE_BIN:-$(command -v claude 2>/dev/null || echo 'claude')}"
DRY_RUN=0
# The workaround-scan Stop hook would force a follow-up reply, and that reply would push the
# eval's required last line (VERDICT: ...) out of the final message. Off for this job's claude -p.
export WORKAROUND_SCAN=off
export SELF_CHECK=off  # same reason: the self-check Stop hook forces a follow-up reply
export ASK_GATE=off    # same reason: the ask-gate Stop hook forces a follow-up reply
CAP_WARNINGS=()

# Write to $LOG always; echo to the terminal ONLY when stdout is a tty.
#
# This used to be `... | tee -a "$LOG"`, which writes to the file AND stdout —
# and the crontab entry redirects stdout to that same file
# (`... auto-maintain.sh >> .../state/auto-maintain.log 2>&1`). Every line
# therefore landed twice; the log was 233 KB of exact pairs. The reason lives
# in `crontab -l`, not in this script, which is why the tee looked correct.
# The tty test keeps interactive runs readable without re-creating the pairing.
log() {
    local line
    line="$(printf '[%s] %s' "$(date '+%Y-%m-%d %H:%M:%S')" "$*")"
    printf '%s\n' "$line" >> "$LOG"
    [[ -t 1 ]] && printf '%s\n' "$line"
    return 0   # a non-tty must not make log() look like a failed command
}
info() { log "INFO  $*"; }
warn() { log "WARN  $*"; }
feature_disabled() { grep -qxF "$1" "${RUN_ROOT:-$PROJ_ROOT}/state/disabled-features" 2>/dev/null; }

clone_alert() {
    local write_log=1
    if [[ "$1" == --no-log ]]; then
        write_log=0
        shift
    fi
    local message="auto-maintain PR-only: $*"
    printf '%s\n' "$message" >&2
    [[ -n "${LOG:-}" && "$write_log" == 1 ]] && warn "$message"
    if [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]]; then
        ( source "$PROJ_ROOT/lib/notify.sh" && notify_send_text "$message" ) >&2 || true
    fi
}

clone_fail() {
    clone_alert "$@"
    exit 1
}

clone_git() { git -C "$RUN_ROOT" "$@"; }

clear_clone_env() {
    local git_var
    for git_var in $git_env "${!GIT_CONFIG_KEY_@}" "${!GIT_CONFIG_VALUE_@}"; do
        unset "$git_var"
    done
    unset UV_PROJECT UV_WORKING_DIR UV_CONFIG_FILE UV_PYTHON UV_PYTHON_INSTALL_DIR
    unset UV_NO_CONFIG UV_NO_SYNC UV_NO_PROJECT UV_ENV_FILE VIRTUAL_ENV
}

load_clone_env() {
    local env_path=$1 line key value
    [[ ! -L "$env_path" ]] || clone_fail "clone .env must not be a symlink"
    [[ -e "$env_path" ]] || return 0
    [[ -f "$env_path" ]] || clone_fail "clone env file must be a regular file"
    while IFS= read -r line || [[ -n "$line" ]]; do
        line=${line%$'\r'}
        line=${line#export }
        key=${line%%=*}
        [[ "$key" != "$line" ]] || continue
        case "$key" in
            GITEA_TOKEN|GITEA_URL|GITEA_API|GITHUB_TOKEN|TELEGRAM_BOT_TOKEN|TELEGRAM_CHAT_ID)
                value=${line#*=}
                case "$value" in
                    \"*\") value=${value:1:-1} ;;
                    \'*\') value=${value:1:-1} ;;
                esac
                export "$key=$value"
                ;;
        esac
    done < "$env_path" || clone_fail "cannot read clone env file"
}

# A real `uv venv --python /usr/bin/python3` links bin/python to the system interpreter (bin/python3 and
# bin/python3.N point at python). Those links, and only those, may resolve outside RUN_ROOT: directly inside a venv's
# bin/, named python, python3 or python3.N, resolving to a root-owned regular file /usr/bin/python3.N. f6 run 2
# builds agent's clone venv this way, so without this the clone run stops at startup.
venv_interpreter_link_ok() {
    local link=$1 resolved=$2 name owner
    [[ "${link%/*}" == "$RUN_ROOT/.venv/bin" || "${link%/*}" == "$RUN_ROOT/.venv-memweave/bin" ]] || return 1
    name=${link##*/}
    [[ "$name" == python || "$name" == python3 || "$name" =~ ^python3\.[0-9]+$ ]] || return 1
    [[ "$resolved" =~ ^/usr/bin/python3\.[0-9]+$ && -f "$resolved" && ! -L "$resolved" ]] || return 1
    owner=$(stat -c %u -- "$resolved") || return 1
    [[ "$owner" == 0 ]]
}

clone_check_paths() {
    local path resolved
    local paths=()
    for path in .git state .venv .venv-memweave scripts uv.lock; do
        path="$RUN_ROOT/$path"
        [[ -e "$path" || -L "$path" ]] && paths+=("$path")
    done
    for path in auto-maintain.log uv-lock.lock uv-cache skill-drafts recall-history.jsonl; do
        if ! resolved=$(realpath -m -- "$RUN_ROOT/state/$path") ||
            [[ "$resolved" != "$RUN_ROOT/"* ]]; then
            clone_fail --no-log "clone state destination escapes RUN_ROOT"
        fi
    done
    [[ ${#paths[@]} -gt 0 ]] || return 0
    if ! timeout 30 find -P "${paths[@]}" -type l -print0 |
        while IFS= read -r -d '' path; do
            resolved=$(realpath -m -- "$path") || exit 1
            [[ "$resolved" == "$RUN_ROOT/"* || "$resolved" == "$RUN_ROOT" ]] ||
                venv_interpreter_link_ok "$path" "$resolved" || exit 1
        done; then
        clone_fail --no-log "clone symlink escapes RUN_ROOT or path scan failed"
    fi
}

clone_check_git() {
    local top git_dir common project_common metadata rc
    clone_git config --get core.worktree >/dev/null 2>&1
    rc=$?
    [[ "$rc" == 1 ]] || clone_fail "clone core.worktree must be unset"
    clone_git config --get-regexp '^url\..*\.(insteadof|pushinsteadof)$' >/dev/null 2>&1
    rc=$?
    [[ "$rc" == 1 ]] || clone_fail "clone URL rewrite config must be unset"

    top=$(clone_git rev-parse --show-toplevel 2>/dev/null) ||
        clone_fail "clone directory is not a git work tree"
    [[ "$top" == "$RUN_ROOT" ]] || clone_fail "use the root of the clone work tree"
    git_dir=$(clone_git rev-parse --absolute-git-dir) || clone_fail "cannot locate clone git directory"
    common=$(clone_git rev-parse --path-format=absolute --git-common-dir) ||
        clone_fail "cannot locate clone common git directory"
    for metadata in "$git_dir" "$common"; do
        metadata=$(realpath -e -- "$metadata") || clone_fail "cannot resolve clone git metadata"
        [[ "$metadata" == "$RUN_ROOT/"* ]] || clone_fail "use a standalone clone with its own git metadata"
    done
    common=$(realpath -e -- "$common") || clone_fail "cannot resolve clone common git directory"
    project_common=$(git -C "$PROJ_ROOT" rev-parse --path-format=absolute --git-common-dir) &&
        project_common=$(realpath -e -- "$project_common") ||
        clone_fail "cannot locate project common git directory"
    [[ "$common" != "$project_common" ]] || clone_fail "clone shares git metadata with PROJ_ROOT"

    clone_check_remote origin EXPECTED_FETCH EXPECTED_PUSH
    clone_check_remote upstream UPSTREAM_FETCH UPSTREAM_PUSH
}

clone_check_remote() {
    local remote=$1 fetch_key=$2 push_key=$3 fetch push
    local http_url='^https?://[^/[:space:]]+(/[^[:space:]]*)?$'
    fetch=$(clone_git remote get-url --all "$remote") ||
        clone_fail "cannot read clone $remote fetch URL"
    push=$(clone_git remote get-url --push --all "$remote") ||
        clone_fail "cannot read clone $remote push URL"
    [[ "$fetch" =~ $http_url && "$push" =~ $http_url ]] ||
        clone_fail "clone $remote must use HTTP(S) for fetch and push"
    if [[ -v "$fetch_key" ]]; then
        [[ "$fetch" == "${!fetch_key}" && "$push" == "${!push_key}" ]] ||
            clone_fail "clone $remote URL changed"
    else
        readonly "$fetch_key=$fetch" "$push_key=$push"
    fi
}

remote_repo() {
    local path=${1#*://}
    path=${path#*/}
    path=${path%/}
    path=${path%.git}
    [[ "$path" =~ ^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$ ]] || return 1
    printf '%s\n' "$path"
}

run_claude() (
    if [[ "$PR_ONLY" == 1 ]]; then
        unset GITEA_TOKEN TELEGRAM_BOT_TOKEN GITHUB_TOKEN
        export GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false
        export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=credential.helper
        export GIT_CONFIG_VALUE_0=
        unset GIT_CONFIG_KEY_1 GIT_CONFIG_VALUE_1
        exec 9>&-
    fi
    "$CLAUDE_BIN" -p "$1"
)

clone_runtime_digest() {
    local env_dir link resolved
    local environments=()
    for env_dir in .venv .venv-memweave; do
        [[ ! -L "$RUN_ROOT/$env_dir" ]] || return 1
        [[ -e "$RUN_ROOT/$env_dir" ]] || continue
        if ! timeout 30 find -P "$RUN_ROOT/$env_dir" -type l -print0 |
            while IFS= read -r -d '' link; do
                resolved=$(realpath -m -- "$link") || exit 1
                [[ "$resolved" == "$RUN_ROOT/$env_dir/"* ]] ||
                    venv_interpreter_link_ok "$link" "$resolved" || exit 1
            done; then
            return 1
        fi
        environments+=("$env_dir")
    done
    if [[ ${#environments[@]} == 0 ]]; then
        printf '%s\n' absent
        return
    fi
    # Hash runtime files and links. Every link target is in the archive, except an allowed system interpreter.
    timeout 120 tar -C "$RUN_ROOT" --sort=name -cf - -- "${environments[@]}" |
        sha256sum
}

clone_code_unchanged() {
    local label=$1 extra flags digest
    shift
    [[ "${PR_ONLY:-0}" == 1 ]] || return 0
    clone_post_gate
    # Include committed, staged, unstaged, and ignored files that can affect imports.
    if flags=$(clone_git ls-files -v -- "$@") &&
        ! grep -q '^[a-zS] ' <<< "$flags" &&
        clone_git diff --quiet --no-ext-diff "$START_SHA" HEAD -- "$@" &&
        clone_git diff --quiet --no-ext-diff --cached "$START_SHA" -- "$@" &&
        clone_git diff --quiet --no-ext-diff -- "$@" &&
        extra=$(clone_git ls-files --others -- "$@") && [[ -z "$extra" ]] &&
        [[ -n "${RUNTIME_DIGEST:-}" ]] &&
        digest=$(clone_runtime_digest) && [[ "$digest" == "$RUNTIME_DIGEST" ]]; then
        return 0
    fi
    clone_alert "$label skipped because clone code differs from START_SHA"
    return 1
}

clone_post_gate() {
    local branch main status
    [[ "${PR_ONLY:-0}" == 1 ]] || return 0
    clone_check_paths
    clone_check_git
    [[ "$DRY_RUN" == 0 ]] || return 0

    branch=$(clone_git branch --show-current) || clone_fail "cannot read current branch"
    main=$(clone_git rev-parse --verify -q refs/heads/main || true)
    if [[ "$branch" == "$WORK_BRANCH" && "$main" == "$LOCAL_MAIN" ]] &&
        clone_git merge-base --is-ancestor "$START_SHA" HEAD; then
        return 0
    fi

    [[ "$UV_LOCK_ACQUIRED" == 1 ]] || clone_fail "clone refs changed while the uv.lock guard is unavailable"
    status=$(clone_git status --porcelain --untracked-files=all) || clone_fail "post-gate violation; cannot read clone status"
    [[ -z "$status" ]] || clone_fail "clone is dirty after post-gate violation; recovery skipped"
    clone_alert "post-gate detected an unexpected branch, main ref, or HEAD history"
    clone_git switch --no-guess "$WORK_BRANCH" || clone_fail "could not return to the work branch"
    if [[ "$main" != "$LOCAL_MAIN" ]]; then
        if [[ -n "$LOCAL_MAIN" ]]; then
            clone_git update-ref refs/heads/main "$LOCAL_MAIN" "$main" ||
                clone_fail "could not restore clone main"
        else
            clone_git update-ref -d refs/heads/main "$main" || clone_fail "could not remove clone main"
        fi
    fi
    clone_fail "post-gate recovery completed in the clone; run stopped"
}

clear_internal_state() {
    unset PR_ONLY RUN_ROOT STATE_DIR LOG LOCKFILE ENV_FILE UV_LOCK_ACQUIRED \
        START_SHA WORK_BRANCH LOCAL_MAIN EXPECTED_FETCH EXPECTED_PUSH \
        UPSTREAM_FETCH UPSTREAM_PUSH FORK_OWNER UPSTREAM_REPO RUNTIME_DIGEST \
        GENERATED_LOCK LOCK_PR_FAILED main_refspec clone_status git_env \
        fork_repo fork_push_repo upstream_repo upstream_owner \
        fork_server push_server upstream_server current_lock head pr_out pr_rc \
        untracked_skills \
        pin_rc recall_root recall_script compare_rc lock_message
}

clone_directory() {
    local clone_dir=${AUTO_MAINTAIN_CLONE_DIR:-} project_path
    [[ "$clone_dir" == /* && -d "$clone_dir" ]] ||
        clone_fail "AUTO_MAINTAIN_CLONE_DIR must be an absolute existing directory"
    project_path=$(realpath -e -- "$PROJ_ROOT") || clone_fail "cannot resolve PROJ_ROOT"
    clone_dir=$(realpath -e -- "$clone_dir") || clone_fail "cannot resolve clone directory"
    case "$clone_dir/" in
        "${project_path%/}/"*) clone_fail "clone must be outside PROJ_ROOT" ;;
    esac
    case "$project_path/" in
        "${clone_dir%/}/"*) clone_fail "PROJ_ROOT must be outside the clone" ;;
    esac
    printf '%s\n' "$clone_dir"
}

load_clone_settings() {
    local env_root
    env_root=$(clone_directory) || exit 1
    load_clone_env "$env_root/.env"
}

legacy_startup() {
    local LOG="$PROJ_ROOT/state/auto-maintain.log"
    mkdir -p "$PROJ_ROOT/state"
    if [[ "$DRY_RUN" == 0 ]] && feature_disabled "uncle-j-auto-maintain"; then
        printf 'switched off by state/disabled-features (%s)\n' "uncle-j-auto-maintain"
        exit 0
    fi
    [[ "$DRY_RUN" == 1 ]] && info "DRY RUN — no changes will be made"
}

for arg in "$@"; do
    [[ "$arg" == "--dry-run" ]] && DRY_RUN=1
done

clear_internal_state || exit 1
case "${AUTO_MAINTAIN_PR_ONLY-0}" in
    1)
        load_clone_settings
        PR_ONLY=${AUTO_MAINTAIN_PR_ONLY-0}
        ;;
    0)
        readonly PROJ_ROOT
        legacy_startup
        [[ -f "$PROJ_ROOT/.env" ]] && set -a && source "$PROJ_ROOT/.env" && set +a
        clear_internal_state || exit 1
        PR_ONLY=0
        ;;
    *) clone_fail "AUTO_MAINTAIN_PR_ONLY must be exactly 0 or 1" ;;
esac
readonly PR_ONLY

RUN_ROOT=$PROJ_ROOT
if [[ "$PR_ONLY" == 1 ]]; then
    RUN_ROOT=$(clone_directory) || exit 1
    PROJ_ROOT=$(realpath -e -- "$PROJ_ROOT") || clone_fail "cannot resolve PROJ_ROOT"
    readonly PROJ_ROOT

    git_env=$(git rev-parse --local-env-vars) || clone_fail "cannot identify git environment overrides"
    clear_clone_env
    clone_check_paths
    clone_check_git
    fork_repo=$(remote_repo "$EXPECTED_FETCH") &&
        fork_push_repo=$(remote_repo "$EXPECTED_PUSH") &&
        upstream_repo=$(remote_repo "$UPSTREAM_FETCH") ||
        clone_fail "origin and upstream URLs must identify an owner and repository"
    FORK_OWNER=${fork_repo%/*}
    UPSTREAM_REPO=$upstream_repo
    upstream_owner=${UPSTREAM_REPO%/*}
    [[ "$fork_repo" == "$fork_push_repo" && "${FORK_OWNER,,}" != "${upstream_owner,,}" ]] ||
        clone_fail "origin fetch and push must use the fork under a different owner from upstream"
    fork_server=${EXPECTED_FETCH#*://}
    push_server=${EXPECTED_PUSH#*://}
    upstream_server=${UPSTREAM_FETCH#*://}
    fork_server=${fork_server%%/*}
    push_server=${push_server%%/*}
    upstream_server=${upstream_server%%/*}
    [[ "${fork_server##*@}" == "${upstream_server##*@}" &&
        "${push_server##*@}" == "${upstream_server##*@}" ]] ||
        clone_fail "origin and upstream must use the same Gitea server"
    readonly FORK_OWNER UPSTREAM_REPO fork_repo fork_push_repo upstream_repo
    readonly upstream_owner fork_server push_server upstream_server git_env
    cd "$RUN_ROOT" || clone_fail "cannot enter clone"
    export PYTHONDONTWRITEBYTECODE=1
fi

LOCKFILE="$RUN_ROOT/uv.lock"
ENV_FILE="$RUN_ROOT/.env"
STATE_DIR="$RUN_ROOT/state"
LOG="$STATE_DIR/auto-maintain.log"
readonly RUN_ROOT STATE_DIR LOG LOCKFILE ENV_FILE
if [[ "$PR_ONLY" == 1 ]]; then
    readonly DRY_RUN
    mkdir -p "$STATE_DIR" || clone_fail "cannot create clone state directory"
    if [[ "$DRY_RUN" == 0 ]] && feature_disabled "uncle-j-auto-maintain"; then
        printf 'switched off by state/disabled-features (%s)\n' "uncle-j-auto-maintain"
        exit 0
    fi
    [[ "$DRY_RUN" == 1 ]] && info "DRY RUN — no changes will be made"
    clear_clone_env
    # Parent Git operations must not execute hooks or a filesystem monitor from the clone.
    export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null
    export GIT_CONFIG_KEY_1=core.fsmonitor GIT_CONFIG_VALUE_1=false
fi

# Keep the guard open until exit so the session hook cannot heal during an upgrade.
if { exec 9>>"$STATE_DIR/uv-lock.lock"; } && flock -w 120 9; then
    readonly UV_LOCK_ACQUIRED=1
else
    readonly UV_LOCK_ACQUIRED=0
    if [[ "$PR_ONLY" == 1 ]]; then
        clone_alert "uv.lock guard unavailable; skipping uv maintenance"
    else
        lock_message="uv.lock guard unavailable; skipping uv maintenance"
        readonly lock_message
        warn "$lock_message"
        printf '%s\n' "$lock_message" >&2
        if [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]]; then
            (source "$PROJ_ROOT/lib/notify.sh" && notify_send_text "$lock_message") >> "$LOG" 2>&1 || true
        fi
    fi
fi

if [[ "$PR_ONLY" == 1 ]]; then
    export UV_PROJECT_ENVIRONMENT="$RUN_ROOT/.venv"
    export UV_CACHE_DIR="$STATE_DIR/uv-cache"
    if [[ "$UV_LOCK_ACQUIRED" == 1 ]]; then
        clone_status=$(clone_git status --porcelain --untracked-files=all) || clone_fail "cannot read clone status"
        readonly clone_status
        [[ -z "$clone_status" ]] || clone_fail "clone is dirty"
    fi
    if [[ "$DRY_RUN" == 0 && "$UV_LOCK_ACQUIRED" == 0 ]]; then
        # A checkout could replace the lockfile while another process is writing it.
        LOCAL_MAIN=$(clone_git rev-parse --verify -q refs/heads/main || true)
        START_SHA=$(clone_git rev-parse --verify HEAD) || clone_fail "cannot resolve clone HEAD"
        WORK_BRANCH=$(clone_git branch --show-current) || clone_fail "cannot read current branch"
        readonly START_SHA LOCAL_MAIN WORK_BRANCH
    elif [[ "$DRY_RUN" == 0 ]]; then
        LOCAL_MAIN=$(clone_git rev-parse --verify -q refs/heads/main || true)
        readonly main_refspec='+refs/heads/main:refs/remotes/upstream/main'
        clone_git fetch --refmap= upstream "$main_refspec" ||
            clone_fail "could not fetch clone upstream/main"
        START_SHA=$(clone_git rev-parse --verify 'refs/remotes/upstream/main^{commit}') ||
            clone_fail "cannot resolve clone upstream/main"
        WORK_BRANCH="auto/maintain-$(date +%Y%m%d)"
        if clone_git show-ref --verify --quiet "refs/heads/$WORK_BRANCH"; then
            clone_git merge-base --is-ancestor "refs/heads/$WORK_BRANCH" "$START_SHA" ||
                clone_fail "work branch has commits outside START_SHA"
        fi
        readonly START_SHA LOCAL_MAIN WORK_BRANCH
        clone_git switch -C "$WORK_BRANCH" "$START_SHA" || clone_fail "could not start the work branch"
    fi
fi

# ── Thresholds ────────────────────────────────────────────────────────────────
declare -A THRESHOLDS=(
    [jcodemunch-mcp]=20
    [jdatamunch-mcp]=20
    [jdocmunch-mcp]=20
)
declare -A GITHUB=(
    [jcodemunch-mcp]="jgravelle/jcodemunch-mcp"
    [jdatamunch-mcp]="jgravelle/jdatamunch-mcp"
    [jdocmunch-mcp]="jgravelle/jdocmunch-mcp"
)

# ── GitHub helpers ────────────────────────────────────────────────────────────
_gh_curl() {
    local auth_args=()
    [[ -n "${GITHUB_TOKEN:-}" ]] && auth_args=(-H "Authorization: Bearer $GITHUB_TOKEN")
    curl -sf "${auth_args[@]}" -H "Accept: application/vnd.github.v3+json" "$@"
}

parse_lock_sha() {
    local pkg=$1
    python3 - "$pkg" "$LOCKFILE" << 'PYEOF' 2>/dev/null || echo "?"
import sys, re
pkg, lockfile = sys.argv[1], sys.argv[2]
try:
    content = open(lockfile).read()
    pattern = (r'\[\[package\]\]\s+name\s*=\s*"' + re.escape(pkg) +
               r'".*?source\s*=\s*\{\s*git\s*=\s*"[^"]+#([a-f0-9]{40})"')
    m = re.search(pattern, content, re.DOTALL)
    print(m.group(1)[:7] if m else "?")
except Exception:
    print("?")
PYEOF
}

commits_behind() {
    local pkg=$1 github=$2
    local installed_sha
    installed_sha=$(parse_lock_sha "$pkg")
    [[ "$installed_sha" == "?" ]] && echo 0 && return
    _gh_curl "https://api.github.com/repos/$github/compare/${installed_sha}...HEAD" \
        | python3 -c "import sys,json
try:
    d=json.load(sys.stdin); print(d.get('ahead_by',0))
except Exception:
    print(0)" 2>/dev/null || echo 0
}

# Print the latest release tag if it contains commits the lock doesn't; else nothing.
#
# The commit-count threshold measures volume, not significance: jdocmunch
# v1.150.1 (a data-loss fix, issue #196) sat unapplied while the pin was only
# 6 commits behind. A published release is the maintainer saying "ship this",
# so it triggers an upgrade on its own. Any API failure prints nothing, which
# leaves the threshold rule in charge — same fail-quiet contract as above.
release_ahead() {
    local pkg=$1 github=$2
    local installed_sha tag ahead
    installed_sha=$(parse_lock_sha "$pkg")
    [[ "$installed_sha" == "?" ]] && return 0
    tag=$(_gh_curl "https://api.github.com/repos/$github/releases/latest" \
        | python3 -c "import sys,json
try:
    print(json.load(sys.stdin).get('tag_name',''))
except Exception:
    pass" 2>/dev/null)
    [[ -z "$tag" ]] && return 0
    ahead=$(_gh_curl "https://api.github.com/repos/$github/compare/${installed_sha}...${tag}" \
        | python3 -c "import sys,json
try:
    print(json.load(sys.stdin).get('ahead_by',0))
except Exception:
    print(0)" 2>/dev/null || echo 0)
    [[ "${ahead:-0}" -gt 0 ]] && echo "$tag"
    return 0
}

fetch_commit_log() {
    local pkg=$1 old_sha=$2 new_sha=$3
    _gh_curl "https://api.github.com/repos/${GITHUB[$pkg]}/compare/${old_sha}...${new_sha}" \
        | python3 -c "
import sys, json
try:
    d = json.load(sys.stdin)
    for c in d.get('commits', []):
        print(c['commit']['message'].split(chr(10))[0])
except Exception:
    pass
" 2>/dev/null || true
}

# Run the upgrade, retrying exactly once if uv's cache is what failed.
#
# uv's on-disk cache is versioned, and a schema change between uv releases can
# leave behind an entry the new binary refuses to read. Observed 2026-07-31
# 03:00 on uv 0.12.0 (three days old at the time):
#
#     × Failed to read `pysqlite3 @ file:///.../pysqlite3-...-linux_x86_64.whl`
#     ├─▶ Failed to deserialize cache entry
#     ╰─▶ array had incorrect length, expected 4
#
# The wheel is a red herring — it is merely the first entry uv happened to read,
# and its marker already scopes it to linux/x86_64 so Windows never installs it.
# Re-running the identical `uv lock` by hand succeeded, twice. Nothing about the
# package, the marker, or the lockfile was wrong.
#
# Left alone this costs a whole night and then some: the job warns, exits 0, and
# does not try again for 24h — and because check_auto_maintain_runtime in
# healthcheck.sh greps only for *shell* errors, the stack can fall arbitrarily
# far behind while auto-maintain still reports itself healthy. Clearing the cache
# is the decisive repair, so do it once, loudly, and only for this signature.
#
# Output is captured rather than streamed because the signature has to be
# grepped; both attempts are appended to the log verbatim, so the record is
# strictly richer than the redirection it replaces.
run_upgrade() {
    local out rc
    local project_args=()
    [[ "$PR_ONLY" == 1 ]] && project_args=(--project "$RUN_ROOT")
    clone_post_gate
    out="$( (cd "$RUN_ROOT" && uv lock "${project_args[@]}" $UPGRADE_FLAGS &&
        clone_post_gate && uv sync --inexact "${project_args[@]}") 2>&1 )"
    rc=$?
    clone_post_gate
    printf '%s\n' "$out" >> "$LOG"
    [[ "$rc" -eq 0 ]] && return 0

    if ! printf '%s' "$out" | grep -q 'Failed to deserialize cache entry'; then
        return "$rc"
    fi

    warn "uv cache entry unreadable (uv schema change?) — clearing cache, retrying once"
    clone_post_gate
    if ! (cd "$RUN_ROOT" && uv cache clean "${project_args[@]}") >> "$LOG" 2>&1; then
        warn "uv cache clean failed — not retrying"
        return "$rc"
    fi

    out="$( (cd "$RUN_ROOT" && uv lock "${project_args[@]}" $UPGRADE_FLAGS &&
        clone_post_gate && uv sync --inexact "${project_args[@]}") 2>&1 )"
    rc=$?
    clone_post_gate
    printf '%s\n' "$out" >> "$LOG"
    if [[ "$rc" -eq 0 ]]; then
        info "Retry after cache clean succeeded."
    else
        warn "Retry after cache clean also failed (rc=$rc)"
    fi
    return "$rc"
}

# ── Part A: threshold-based upgrade ──────────────────────────────────────────
info "=== Part A: Package freshness check ==="
# Hold state/uv-lock.lock for the whole run (fd 9 stays open until exit). A session
# starting while `uv lock` rewrites uv.lock runs heal, and heal must not compare or
# restore a lock mid-upgrade; it takes this lock and skips while it is held. Our own
# calls pass UV_LOCK_HELD=1 because this process already holds it.
LOCK_PR_ARGS=(--repo "$RUN_ROOT")
[[ "$DRY_RUN" -eq 1 ]] && LOCK_PR_ARGS+=(--dry-run)
lock_pr() {
    local action=$1
    local args=("$action" "${LOCK_PR_ARGS[@]}")
    if [[ "$PR_ONLY" == 1 ]]; then
        args=("${LOCK_PR_ARGS[@]}" "$action")
        [[ "$action" == open ]] && args+=(--upstream-repo "$UPSTREAM_REPO")
    fi
    UV_LOCK_HELD=1 python3 "$PROJ_ROOT/scripts/uv-lock-pr.py" "${args[@]}"
}
if [[ "$UV_LOCK_ACQUIRED" == 1 ]]; then
    clone_post_gate
    LOCK_HEAL_OUT=$(lock_pr heal 2>&1)
    clone_post_gate
    info "uv.lock heal: $LOCK_HEAL_OUT"
fi
PACKAGES_TO_UPGRADE=()

for pkg in jcodemunch-mcp jdatamunch-mcp jdocmunch-mcp; do
    threshold="${THRESHOLDS[$pkg]}"
    github="${GITHUB[$pkg]}"
    behind=$(commits_behind "$pkg" "$github")
    info "$pkg: ${behind} commits behind HEAD (threshold: ${threshold})"
    if [[ "$behind" -gt "$threshold" ]]; then
        info "$pkg EXCEEDS threshold — queued for upgrade"
        PACKAGES_TO_UPGRADE+=("$pkg")
        continue
    fi
    new_release=$(release_ahead "$pkg" "$github")
    if [[ -n "$new_release" ]]; then
        info "$pkg: release $new_release is newer than the pin — queued for upgrade"
        PACKAGES_TO_UPGRADE+=("$pkg")
    fi
done

UPGRADED=0
GENERATED_LOCK=""
UPGRADE_RANGES=""
BREAKING_FLAGS=()
declare -A OLD_SHAS
if [[ "$UV_LOCK_ACQUIRED" == 0 ]]; then
    info "Package upgrades skipped because the uv.lock guard is unavailable."
elif [[ "${#PACKAGES_TO_UPGRADE[@]}" -gt 0 ]]; then
    UPGRADE_FLAGS=""
    for pkg in "${PACKAGES_TO_UPGRADE[@]}"; do
        UPGRADE_FLAGS="$UPGRADE_FLAGS --upgrade-package $pkg"
    done

    declare -A OLD_SHAS
    for pkg in "${PACKAGES_TO_UPGRADE[@]}"; do
        OLD_SHAS[$pkg]=$(parse_lock_sha "$pkg")
    done

    info "Upgrading: ${PACKAGES_TO_UPGRADE[*]}"
    if [[ "$DRY_RUN" -eq 1 ]]; then
        info "DRY RUN: would run: cd $RUN_ROOT && uv lock $UPGRADE_FLAGS && uv sync --inexact"
    else
        if run_upgrade; then
            info "Upgrade succeeded."
            UPGRADED=1
            if [[ "$PR_ONLY" == 1 ]]; then
                GENERATED_LOCK=$(clone_git hash-object uv.lock) || clone_fail "cannot identify upgraded uv.lock"
            fi
        else
            warn "Upgrade FAILED — see $LOG for details"
        fi
    fi
else
    info "All packages within threshold. No upgrade needed."
fi

readonly GENERATED_LOCK

if [[ "$PR_ONLY" == 1 ]]; then
    clone_post_gate
    RUNTIME_DIGEST=$(clone_runtime_digest) || RUNTIME_DIGEST=""
    readonly RUNTIME_DIGEST
fi

# ── Part B: post-upgrade evaluation (all packages) ───────────────────────────
info "=== Part B: Post-upgrade evaluation ==="
JCODEMUNCH="$RUN_ROOT/.venv/bin/jcodemunch-mcp"

# Verdict handling lives in lib/ so tests can drive every branch. Sourced
# FAIL-CLOSED on purpose: this script runs `set -uo pipefail` with no `set -e`,
# so a failed source would not abort it — Part B would call undefined functions,
# the `while read` below would consume an empty stream, and the package would be
# evaluated with NO info and NO warn line emitted at all. That silence is
# indistinguishable from success in the log, which is the exact defect this
# block exists to prevent. Skip the evaluation loudly instead.
VERDICT_LIB="$PROJ_ROOT/lib/eval-verdict.sh"
EVAL_READY=1
if [[ -r "$VERDICT_LIB" ]] && source "$VERDICT_LIB"; then
    for _fn in extract_eval_verdict classify_eval_verdict; do
        if ! declare -F "$_fn" >/dev/null 2>&1; then
            warn "lib/eval-verdict.sh sourced but $_fn is undefined — Part B evaluation SKIPPED"
            EVAL_READY=0
        fi
    done
else
    warn "cannot source $VERDICT_LIB — Part B evaluation SKIPPED (no verdicts will be checked)"
    EVAL_READY=0
fi

if [[ "$EVAL_READY" -eq 0 ]]; then
    info "Part B skipped: verdict handling unavailable."
elif [[ "$UPGRADED" -eq 1 || ( "$DRY_RUN" -eq 1 && "${#PACKAGES_TO_UPGRADE[@]}" -gt 0 ) ]]; then
    for pkg in "${PACKAGES_TO_UPGRADE[@]}"; do
        old_sha="${OLD_SHAS[$pkg]:-?}"
        new_sha=$(parse_lock_sha "$pkg")

        if [[ "$old_sha" == "?" || "$old_sha" == "$new_sha" ]]; then
            info "$pkg: SHA unchanged — skipping evaluation"
            continue
        fi

        info "$pkg: evaluating upgrade ${old_sha}→${new_sha}"
        UPGRADE_RANGES+="$pkg (${old_sha}→${new_sha}), "

        commits=$(fetch_commit_log "$pkg" "$old_sha" "$new_sha")
        if [[ -z "$commits" ]]; then
            warn "$pkg: could not fetch commit log (GitHub API issue) — skipping"
            continue
        fi

        # A keyword grep cannot decide this, and pretending it can is how the
        # one real breaking change in this upgrade reached us unflagged. Both
        # failure directions were measured against the actual 1e177b0..9d720c1
        # range (239 commits):
        #
        #   False positive — unanchored `breaking` matched "unbreaking CI lint".
        #     That was the ONLY hit in 239 commits, so the single thing this
        #     gate ever reported was noise. `\b` fixes it: "unbreaking" has no
        #     word boundary before "breaking".
        #
        #   False negative — the real contract change announced itself as
        #     "content_hash stops riding every get_symbol_source response".
        #     No marker, no "breaking", no "removed". Widening to `stops` is
        #     NOT the fix: upstream uses it for ordinary bug fixes 17 times in
        #     the same range ("stops calling a valid license unlicensed"), so
        #     that trade buys one true positive for sixteen false ones.
        #
        # Nothing here parses BREAKING CHANGE footers, because fetch_commit_log
        # keeps only the subject line (see the split at its python filter) —
        # a footer is not present in $commits to be matched. Zero commits in
        # the range used one anyway, so parsing them would add cost and no
        # recall. Fix the fetch first if that ever changes.
        #
        # So this grep is demoted to a HINT that widens the prompt, and is no
        # longer the gate on whether breaking changes get considered. Recall
        # now comes from the model reading the whole log — which identified
        # v1.108.208 correctly today with no help from this regex at all.
        breaking=$(printf '%s\n' "$commits" | grep -iE '\bbreaking\b|BREAKING[ -]CHANGE|\bdeprecat|\bincompatible\b|^[a-z]+(\([^)]*\))?!:' || true)
        [[ -n "$breaking" ]] && BREAKING_FLAGS+=("$pkg")

        jcm_tools=""
        if [[ "$pkg" == "jcodemunch-mcp" && -x "$JCODEMUNCH" ]] &&
            clone_code_unchanged "jcodemunch tool list" scripts lib features ':(top,glob)*.py'; then
            jcm_tools=$("$JCODEMUNCH" claude-md --format append 2>/dev/null || true)
            [[ "$jcm_tools" == *"No new tools"* ]] && jcm_tools=""
        fi

        if [[ "$DRY_RUN" -eq 1 ]]; then
            info "DRY RUN: would evaluate $pkg with claude -p"
            [[ -n "$breaking" ]] && info "DRY RUN: breaking changes detected: $breaking"
            [[ -n "$jcm_tools" ]] && info "DRY RUN: new jcodemunch tools: $jcm_tools"
            continue
        fi

        EVAL_PROMPT="The $pkg package was just upgraded in $RUN_ROOT (${old_sha}→${new_sha}).

Commit log (one subject line per commit):
$commits
${breaking:+
KEYWORD HINT — these subjects matched a breaking-change pattern. This is a
hint, not a finding: judge each one yourself, and do not treat a match as
proof. Past matches have been false positives.
$breaking
}${jcm_tools:+
NEW JCODEMUNCH TOOLS not yet in CLAUDE.md:
$jcm_tools
}
Your tasks — do all that apply, nothing else:
1. Read the WHOLE commit log above and decide for yourself whether any change is
   caller-visible: a field that stopped being returned, a default that flipped, a
   renamed or removed argument, a response shape that changed. Do this whether or
   not the keyword hint fired — it usually will not. Subject lines here rarely say
   'breaking'; the last real one read 'X stops riding every Y response'. Where the
   log is ambiguous, read the installed source rather than guessing from the
   subject — through jcodemunch, not the shell (grep-guard denies cat/grep/sed on
   source under $RUN_ROOT, .venv included): mcp__jcodemunch__resolve_repo(path=
   \"$RUN_ROOT\") for the repo id, then mcp__jcodemunch__index_dependency(repo=<id>,
   package=\"${pkg//-/_}\") — the import name, not the distribution name — then
   search_symbols / search_text / get_symbol_source on the repo id it returns.
2. If new tools or routing changes are needed: update $RUN_ROOT/CLAUDE.md. Keep
   existing formatting and section structure. Do NOT edit ~/.claude/CLAUDE.md — on
   this host it does not exist; the repo copy is the only one, and install.sh is
   what propagates it where that path does exist. CLAUDE.md has a hard size cap
   (agy reads it with a 24,000-byte limit): after editing, run
   '.venv/bin/python -m pytest -q tests/test_ask_agy.py -k fits'. If it fails,
   shorten your addition (or an older line it supersedes) until it passes.
3. If a caller-visible change is present: append a brief entry under the TOPMOST
   '## <date>' heading in $RUN_ROOT/HANDOFF.md — that is the current session's
   section. Do not search for a heading named 'What happened'; the only literal one
   is a legacy section thousands of lines down. Format exactly:
   '- **$pkg breaking change**: <one sentence — what changed and what callers must update>'.
4. Commit ONLY the files you edited, staged by explicit path — 'git add CLAUDE.md
   HANDOFF.md', never 'git add -a' or '.'. uv.lock is frequently dirty here and must
   never be swept into a per-package commit: commits_behind() reads its SHAs, so a
   lock that moves under the wrong message disarms this job. Message:
   'chore: post-upgrade sync — $pkg ${old_sha}→${new_sha}'.
   Note that scripts/win/checkpoint.sh auto-commits 'chk: HH:MM:SS' after each edit,
   so pin BASE=\$(git rev-parse HEAD) BEFORE your first edit and soft-reset to that
   exact SHA before committing — a wider reset would sweep in unrelated commits.
5. If nothing requires a change, do nothing and exit cleanly.
6. If a write is blocked by a permission or guard, say so explicitly in your final
   message and name the file — a silent no-op is indistinguishable from success in
   the log, and this job cannot tell the difference.
7. END YOUR FINAL MESSAGE WITH EXACTLY ONE of these lines, alone on the last line,
   no backticks and no trailing text. This job parses it; without it the run is
   recorded as a failure:
     VERDICT: changed              — you edited and committed CLAUDE.md and/or HANDOFF.md
     VERDICT: no-change-required   — you read the log and nothing was caller-visible
     VERDICT: blocked <reason>     — you could not complete the task; say why in <reason>"

        # Two defects lived in the four lines this replaced, and the 2026-08-21
        # 03:00 run demonstrates both.
        #
        # 1. NO CWD. PROJ_ROOT is computed at the top of this script and was
        #    never used to root the agent. cron starts at $HOME, and a headless
        #    Claude session can only reach its working directory, so every path
        #    into the repo was denied — Read, Bash and every mcp__jcodemunch__*
        #    call. The agent never even got as far as the edit-surface guard.
        #    Four consecutive upgrade ranges went unanalysed this way.
        #
        # 2. EXIT 0 WAS THE WHOLE TEST. `claude -p` exits 0 for a session that
        #    did nothing, so `info "evaluation complete"` was printed directly
        #    over an agent message that opened "Blocked — nothing was written to
        #    the stack repo." Task 6 had ALREADY told the agent to announce a
        #    block, and it complied exactly; the script threw the answer away.
        #
        # Note the criterion cannot be a bare diff check: task 5 makes "nothing
        # required a change" a legitimate outcome, indistinguishable by diff
        # from a blocked one. Hence the verdict line, cross-checked against the
        # delta so `changed` cannot be claimed without evidence.
        if [[ "$PR_ONLY" == 1 ]]; then
            EVAL_PROMPT+="

Stay on the current work branch and work only inside $RUN_ROOT.
Leave uv.lock untouched. The parent job handles publishing both PRs."
        fi

        clone_post_gate
        EVAL_OUT="$(mktemp "$RUN_ROOT/state/eval-${pkg}-XXXXXX.txt")"
        # The eval is the longest phase in the run (~2 min/package), so it is
        # the widest window for an interruption to orphan this file.
        trap 'rm -f "$EVAL_OUT"' EXIT
        BASE_SHA="$(git -C "$RUN_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"

        # cd in a subshell: roots the agent without moving this script's cwd.
        ( cd "$RUN_ROOT" && run_claude "$EVAL_PROMPT" ) > "$EVAL_OUT" 2>&1
        eval_rc=$?
        clone_post_gate
        cat "$EVAL_OUT" >> "$LOG"

        verdict="$(extract_eval_verdict "$EVAL_OUT")"

        # Scoped to the two files the prompt allows, by path. A bare HEAD
        # comparison would let an unrelated commit — scripts/win/checkpoint.sh
        # auto-commits 'chk: HH:MM:SS' — forge a `changed` verdict.
        touched=""
        if [[ "$BASE_SHA" != "unknown" ]]; then
            touched="$(git -C "$RUN_ROOT" diff --name-only "$BASE_SHA"..HEAD -- CLAUDE.md HANDOFF.md 2>/dev/null)"
        fi
        if [[ "$PR_ONLY" == 1 ]]; then
            touched+="$(clone_git status --porcelain --untracked-files=all -- \
                CLAUDE.md HANDOFF.md 2>/dev/null)"
        else
            touched+="$(git -C "$RUN_ROOT" status --porcelain -- \
                CLAUDE.md HANDOFF.md 2>/dev/null)"
        fi

        # An unconditional line, so the ABSENCE of a classification line below is
        # bounded by a known-present neighbour. Without it, a classifier that
        # emits nothing is indistinguishable in the log from Part B never having
        # reached this package — which is the same read-silence-as-success
        # failure this whole block exists to prevent.
        info "$pkg: evaluation returned rc=$eval_rc, classifying"

        while IFS=$'\t' read -r _level _msg; do
            case "$_level" in
                WARN) warn "$pkg: $_msg" ;;
                *)    info "$pkg: $_msg" ;;
            esac
        done < <(classify_eval_verdict \
                     "$eval_rc" "$verdict" "$touched" "$BASE_SHA" \
                     "$(tail -3 "$EVAL_OUT" | tr '\n' ' ')")

        # CLAUDE.md must fit agy's per-file cap with the rules block; syncs that append
        # notes pushed it over before (HANDOFF 2026-10-30). Checked here, not trusted to
        # the prompt. pytest exit 1 = over cap; anything else = the check couldn't run.
        if [[ "$touched" == *CLAUDE.md* ]] &&
            clone_code_unchanged "CLAUDE.md cap check" scripts tests lib features \
                pyproject.toml pytest.ini .pytest.ini setup.cfg tox.ini ':(top,glob)*.py'; then
            if [[ -x "$RUN_ROOT/.venv/bin/python" ]]; then
                ( cd "$RUN_ROOT" && .venv/bin/python -m pytest -q tests/test_ask_agy.py -k fits ) >> "$LOG" 2>&1
                cap_rc=$?
                clone_post_gate
                if [[ "$cap_rc" -eq 1 ]]; then
                    warn "$pkg: CLAUDE.md is over agy's 24,000-byte cap after this sync — trim it"
                    CAP_WARNINGS+=("$pkg")
                elif [[ "$cap_rc" -ne 0 ]]; then
                    warn "$pkg: CLAUDE.md cap check skipped (pytest rc=$cap_rc)"
                else
                    info "$pkg: CLAUDE.md within agy's cap"
                fi
            else
                warn "$pkg: CLAUDE.md cap check skipped (no .venv python)"
            fi
        fi

        rm -f "$EVAL_OUT"
        trap - EXIT
    done
else
    info "No upgrade performed and no packages queued — post-upgrade evaluation skipped."
fi

clone_post_gate

# ── Part C: draft untracked global-skills for Telegram approval ──────────────
info "=== Part C: Untracked global-skills check ==="

DRAFTS_DIR="$RUN_ROOT/state/skill-drafts"
mkdir -p "$DRAFTS_DIR"

clone_untracked_skills() {
    local skill_status
    while IFS= read -r -d '' skill_status; do
        [[ "$skill_status" == '?? global-skills/'*'/SKILL.md' ]] || continue
        skill_status=${skill_status#'?? '}
        printf '%s\0' "${skill_status%/SKILL.md}"
    done < <(clone_git status --porcelain --untracked-files=all -z -- global-skills)
}

copy_clone_draft() {
    local source=$1 destination=$2 resolved_skill resolved_draft
    clone_post_gate
    resolved_skill=$(realpath -e -- "$source") || clone_fail "cannot resolve skill draft source"
    [[ "$resolved_skill" == "$RUN_ROOT/"* ]] || clone_fail "skill draft source escapes RUN_ROOT"
    resolved_draft=$(realpath -m -- "$destination") || clone_fail "cannot resolve skill draft path"
    [[ "$resolved_draft" == "$RUN_ROOT/"* ]] || clone_fail "skill draft path escapes RUN_ROOT"
    cp --remove-destination -- "$source" "$destination" || clone_fail "cannot copy skill draft"
}

if [[ "$PR_ONLY" == 1 ]]; then
    mapfile -d '' -t untracked_skills < <(clone_untracked_skills)
else
    UNTRACKED=$(git -C "$RUN_ROOT" status --porcelain 2>/dev/null \
        | grep "^?? global-skills/" | sed 's/^?? //' | sed 's|/$||' || true)
    mapfile -t untracked_skills < <(printf '%s' "$UNTRACKED")
fi

readonly untracked_skills
SKILL_NAMES=()
SKILL_DRAFT_IDS=()

if [[ "${#untracked_skills[@]}" == 0 ]]; then
    info "No untracked global-skills files."
else
    for skill_dir in "${untracked_skills[@]}"; do
        skill_name=$(basename "$skill_dir")
        skill_md="$RUN_ROOT/$skill_dir/SKILL.md"
        [[ ! -f "$skill_md" ]] && continue
        SKILL_NAMES+=("$skill_name")

        if [[ "$DRY_RUN" -eq 1 ]]; then
            info "DRY RUN: would draft skill for approval: $skill_name"
            continue
        fi

        # Generate a 6-char hex ID from the skill name (stable, reproducible)
        SKILL_ID=$(printf '%s' "$skill_name" | md5sum | cut -c1-6)
        DRAFT_PATH="$DRAFTS_DIR/${SKILL_ID}-skill-draft.md"
        if [[ "$PR_ONLY" == 1 ]]; then
            copy_clone_draft "$skill_md" "$DRAFT_PATH"
        else
            cp "$skill_md" "$DRAFT_PATH"
        fi
        SKILL_DRAFT_IDS+=("$SKILL_ID")
        info "Drafted: $skill_name → $DRAFT_PATH (id=$SKILL_ID)"
    done </dev/null

    if [[ "${#SKILL_NAMES[@]}" -gt 0 && "$DRY_RUN" -eq 0 ]]; then
        source "$PROJ_ROOT/lib/notify.sh" 2>/dev/null || true
        DRAFT_LIST=""
        for i in "${!SKILL_NAMES[@]}"; do
            DRAFT_LIST="${DRAFT_LIST}"$'\n'"• <b>${SKILL_NAMES[$i]}</b> — id: <code>${SKILL_DRAFT_IDS[$i]:-?}</code>"
        done
        notify_send_text "📋 <b>New skill(s) ready for review:</b>${DRAFT_LIST}

Reply <code>promote &lt;id&gt;</code> to classify and install." \
            || warn "Telegram notify failed (non-fatal)"
    fi
fi

# ── Part D: pin embedding canary (first-time or after model upgrade) ─────────
info "=== Part D: Embedding canary ==="
CANARY_FILE="$HOME/.code-index/embed_canary.json"
MODEL_DIR="$HOME/.code-index/models/all-MiniLM-L6-v2"

if [[ ! -d "$MODEL_DIR" ]] &&
    clone_code_unchanged "Embedding model download" scripts lib features ':(top,glob)*.py'; then
    info "Embedding model not downloaded — downloading now..."
    if [[ "$DRY_RUN" -eq 0 ]]; then
        "$RUN_ROOT/.venv/bin/jcodemunch-mcp" download-model >> "$LOG" 2>&1 && \
            info "Model downloaded." || warn "Model download failed (non-fatal)"
    else
        info "DRY RUN: would run jcodemunch-mcp download-model"
    fi
fi

if [[ ! -f "$CANARY_FILE" ]]; then
    info "Embedding canary not yet pinned — pinning baseline..."
    if [[ "$DRY_RUN" -eq 1 ]]; then
        info "DRY RUN: would pin embedding canary via claude -p"
    else
        PIN_PROMPT="Call the check_embedding_drift MCP tool with capture=true to pin the embedding canary baseline for the Uncle-J-s-Refinery repo. Do nothing else."
        if [[ "$PR_ONLY" == 1 ]]; then
            PIN_PROMPT+=" Stay on the current branch and use only the clone at $RUN_ROOT."
        fi
        run_claude "$PIN_PROMPT" >> "$LOG" 2>&1
        readonly pin_rc=$?
        clone_post_gate
        if [[ "$pin_rc" == 0 ]]; then
            info "Embedding canary pinned."
        else
            warn "Canary pin failed (non-fatal — will retry on next auto-maintain run)"
        fi
    fi
else
    info "Embedding canary already pinned — skipping."
fi

# ── Part E: land uv.lock through a PR ─────────────────────────────────────────
clone_post_gate
info "=== Part E: uv.lock PR ==="
LOCK_PR_NOTE=""
LOCK_PR_FAILED=0
if [[ "$UV_LOCK_ACQUIRED" == 0 ]]; then
    LOCK_PR_OUT="uv.lock PR skipped because the guard is unavailable."
elif LOCK_PR_OUT=$(lock_pr open 2>&1); then
    clone_post_gate
    # Leave a clean clone for the next run only if the published lock is
    # still the job's unstaged upgrade.
    if [[ "$PR_ONLY" == 1 && -n "$GENERATED_LOCK" ]]; then
        current_lock=$(clone_git hash-object uv.lock) || clone_fail "cannot check upgraded uv.lock"
        readonly current_lock
        if [[ "$current_lock" == "$GENERATED_LOCK" ]] &&
            clone_git diff --cached --quiet -- uv.lock; then
            clone_git restore --worktree -- uv.lock || clone_fail "could not clear the published lock change"
        fi
    fi
    case "$LOCK_PR_OUT" in
        OPENED\ *|UPDATED\ *) LOCK_PR_NOTE="uv.lock PR: ${LOCK_PR_OUT#* }. " ;;
    esac
else
    LOCK_PR_FAILED=1
    warn "uv.lock PR failed — see auto-maintain.log"
    LOCK_PR_NOTE="⚠️ uv.lock PR failed — see auto-maintain.log. "
fi
readonly LOCK_PR_FAILED
info "$LOCK_PR_OUT"

# ── Re-index whatever this run committed ──────────────────────────────────────
# The reindex crons fire at 01:00 and 01:30 — two hours BEFORE this job runs and
# commits. Every commit made here therefore sat un-indexed through the 07:00
# healthcheck and tripped stack-not-at-head, then self-healed ~22 hours later.
# healthcheck-notify.log shows that ordering alone producing a failure
# notification on EVERY scheduled run from 2026-08-03 to 2026-08-28 — twenty
# consecutive alerts, which is how a real failure gets missed.
#
# Reindexing here is causal rather than a race; the crons stay as the daily
# safety net for changes arriving by other routes (a pull, a direct commit).
# Both scripts no-op in ~2s when nothing changed and take their own atomic lock
# dirs, so overlapping with a cron run is safe. Non-fatal by design: a failed
# reindex must not fail the maintenance run, and the cron retries in the morning.
#
# NOTE ON THE LOG LINES BELOW: both scripts also exit 0 when they SKIP on a held
# lock, so exit status cannot distinguish "reindexed" from "skipped". These lines
# therefore claim only that the step ran. The per-script logs are authoritative.
if [[ "${PR_ONLY:-0}" == 1 ]]; then
    info "Clone run: checkout reindex deferred until changes land"
elif [[ "$DRY_RUN" -eq 1 ]]; then
    info "DRY RUN: would re-index jcodemunch + jdocmunch"
else
    if bash "$PROJ_ROOT/scripts/jcodemunch-reindex.sh" >> "$LOG" 2>&1; then
        info "jcodemunch reindex step ok — outcome in state/jcodemunch-reindex.log"
    else
        warn "jcodemunch reindex failed (non-fatal — 01:00 cron will retry)"
    fi
    if bash "$PROJ_ROOT/scripts/jdocmunch-reindex.sh" >> "$LOG" 2>&1; then
        info "jdocmunch reindex step ok — outcome in state/jdocmunch-reindex.log"
    else
        warn "jdocmunch reindex failed (non-fatal — 01:30 cron will retry)"
    fi
fi

# ── Post-upgrade recall bench ─────────────────────────────────────────────────
if feature_disabled recall-bench; then
    info "Recall bench switched off by state/disabled-features (recall-bench)"
elif [[ "$DRY_RUN" -eq 1 ]]; then
    if [[ "${#PACKAGES_TO_UPGRADE[@]}" -gt 0 && "${UV_LOCK_ACQUIRED:-1}" == 1 ]]; then
        info "DRY RUN: would run recall bench"
    fi
elif [[ "$UPGRADED" -eq 1 ]] &&
    clone_code_unchanged "Recall bench" scripts lib features ':(top,glob)*.py'; then
    recall_timeout=${RECALL_BENCH_TIMEOUT:-1800}
    recall_root="${RUN_ROOT:-$PROJ_ROOT}"
    readonly recall_root recall_script="$recall_root/scripts/recall_bench.py"
    RECALL_OUTPUT=$(timeout "$recall_timeout" python3 "$recall_script" run --record-history 2>&1)
    RECALL_RC=$?
    clone_post_gate
    printf '%s\n' "$RECALL_OUTPUT" >> "$LOG"
    recall_recorded_pattern=$'(^|\n)history: recorded [0-9]{4}-[0-9]{2}-[0-9]{2}($|\n)'
    if [[ "$RECALL_RC" -eq 124 ]]; then
        warn "Recall bench timed out (run, limit $recall_timeout seconds)"
    elif [[ "$RECALL_RC" -le 1 && "$RECALL_OUTPUT" =~ $recall_recorded_pattern ]]; then
        RECALL_SUMMARY=$(timeout "$recall_timeout" python3 "$recall_script" compare 2>> "$LOG")
        readonly compare_rc=$?
        clone_post_gate
        case "$compare_rc" in
            0) info "$RECALL_SUMMARY" ;;
            3)
                warn "$RECALL_SUMMARY"
                if [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]]; then
                    RECALL_HTML=$(sed 's/\&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g' <<< "$RECALL_SUMMARY")
                    (source "$PROJ_ROOT/lib/notify.sh" && notify_send_text "$RECALL_HTML") >> "$LOG" 2>&1 ||
                        warn "Recall bench alert failed (non-fatal)"
                fi
                ;;
            124) warn "Recall bench timed out (compare, limit $recall_timeout seconds)" ;;
            *) warn "Recall bench comparison failed (non-fatal) — see $LOG" ;;
        esac
    else
        warn "Recall bench failed (non-fatal, exit $RECALL_RC) — see $LOG"
    fi
fi

# ── Telegram notification ─────────────────────────────────────────────────────
if [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" && "$DRY_RUN" -eq 0 ]]; then
    SUMMARY="auto-maintain: "
    if [[ "$UPGRADED" -eq 1 ]]; then
        if [[ -n "${UPGRADE_RANGES:-}" ]]; then
            SUMMARY+="upgraded: ${UPGRADE_RANGES%, }. "
        else
            SUMMARY+="upgraded ${PACKAGES_TO_UPGRADE[*]}. "
        fi
        [[ "${#BREAKING_FLAGS[@]}" -gt 0 ]] && SUMMARY+="⚠️ breaking changes in ${BREAKING_FLAGS[*]} — see HANDOFF.md. "
        [[ "${#CAP_WARNINGS[@]}" -gt 0 ]] && SUMMARY+="⚠️ CLAUDE.md over agy's cap after ${CAP_WARNINGS[*]} sync — trim it. "
    fi
    [[ "${#SKILL_NAMES[@]}" -gt 0 ]] && SUMMARY+="drafted ${#SKILL_NAMES[@]} skill(s) for approval. "
    SUMMARY+="$LOCK_PR_NOTE"
    [[ "$UPGRADED" -eq 0 && "${#SKILL_NAMES[@]}" -eq 0 && -z "$LOCK_PR_NOTE" ]] && SUMMARY+="nothing to do."
    source "$PROJ_ROOT/lib/notify.sh" 2>/dev/null && notify_send_text "$SUMMARY" || true
fi

clone_post_gate
if [[ "${PR_ONLY:-0}" == 1 && "$DRY_RUN" == 0 && "$UV_LOCK_ACQUIRED" == 1 ]]; then
    head=$(clone_git rev-parse HEAD) || clone_fail "cannot read work branch HEAD"
    readonly head
    if [[ "$head" != "$START_SHA" ]]; then
        clone_git push origin "HEAD:refs/heads/$WORK_BRANCH" || clone_fail "could not push work branch"
        pr_out=$(python3 "$PROJ_ROOT/scripts/gitea_pr.py" open --repo "$UPSTREAM_REPO" \
            --head "$FORK_OWNER:$WORK_BRANCH" --title "Nightly maintenance: $WORK_BRANCH" \
            --body "Updates to maintenance guidance from the nightly package review." 2>&1)
        readonly pr_rc=$? pr_out
        info "$pr_out"
        [[ "$pr_rc" -eq 0 ]] || clone_fail "could not open maintenance PR; see clone log"
    fi
    [[ "$LOCK_PR_FAILED" -eq 0 ]] || clone_fail "uv.lock PR failed; see clone log"
fi

clone_post_gate
info "=== auto-maintain complete ==="
exit 0
