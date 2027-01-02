#!/usr/bin/env bash
# One-shot installer for the Claude retrieval stack on Debian/Ubuntu Linux.
#
# Usage:
#   ./install.sh                    # install stack + register MCP servers + run healthcheck
#   ./install.sh --update           # git pull + re-run only changed sections (idempotent)
#   ./install.sh --yes              # take defaults and run repairs unattended
#   ./install.sh --skip-optional    # skip MotherDuck warm-cache
#   ./install.sh --non-interactive  # skip all optional-feature prompts (CI/automation)
#   MODEL_FIT=y ./install.sh        # also shortlist local LLMs that fit this machine (default n)
#
# --update flow: fetches origin/main, pulls if behind, re-execs the new script,
#   then runs only the sections affected by what changed (skills, deps, docs, etc.).
#   If install.sh itself changed, runs the full install automatically.
#
# MCP servers are always registered (--auto-register is now the default).
# After install, restart Claude Code then run: bash healthcheck.sh
#
# Re-runs are idempotent.

set -euo pipefail
STACK_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="$(readlink -f "$0")"
cd "$STACK_ROOT"

# shellcheck source=lib/install-update.sh
source "$STACK_ROOT/lib/install-update.sh"

AUTO_REGISTER=1
SKIP_OPTIONAL=0
NON_INTERACTIVE=0
YES=0
UPDATE=0
SELF_UPDATED="${SELF_UPDATED:-0}"
for arg in "$@"; do
    case "$arg" in
        --auto-register)   AUTO_REGISTER=1 ;;
        --skip-optional)   SKIP_OPTIONAL=1 ;;
        --non-interactive) NON_INTERACTIVE=1 ;;
        --yes)             YES=1; NON_INTERACTIVE=1 ;;
        --update)          UPDATE=1 ;;
    esac
done
export NON_INTERACTIVE

if (( YES )); then
    export GIT_TERMINAL_PROMPT=0
    exec </dev/null
fi
mkdir -p "$STACK_ROOT/state"
log="$STACK_ROOT/state/install-skipped.log"
touch "$log"
first_line=$(wc -l < "$log")
current_step=Setup
printf -v retry 'bash %q --yes' "$SCRIPT"
step()  { current_step="$*"; printf '\n==> %s\n' "$*"; }
# Put in front of a download: a name lookup or a connection that failed once usually works a moment later.
again() {
    local try
    for try in 1 2 3; do
        "$@" && return 0
        (( try == 3 )) && return 1
        printf '    try %s of 3 failed, trying again in %s s: %s\n' "$try" "${INSTALL_RETRY_WAIT:-15}" "$*" >&2
        sleep "${INSTALL_RETRY_WAIT:-15}"
    done
}
download_uv() { curl -LsSf https://astral.sh/uv/install.sh | sh; }
ok()    { printf '    OK  %s\n' "$*"; }
warn() {
    local reason=${1//$'\n'/ }
    local fix=${2:-}
    printf '    !!  %s — run: %s\n' "$reason" "$fix" >&2
    local line="$current_step | $reason | $fix"
    if [[ ${3:-} == --once ]] && grep -Fqx -- "$line" "$log"; then
        return 0
    fi
    printf '%s\n' "$line" >> "$log"
}
fatal() {
    warn "$@"
    reported=1
    exit 1
}
finish_install() {
    local rc=$?
    if (( rc && ! ${reported:-0} )); then warn "installer exited with status $rc at line $1" "$retry"; fi
    local count=$(( $(wc -l < "$log") - first_line ))
    (( count > 0 )) || return 0
    printf '\nNot done this run (%s steps, %s):\n' "$count" "$log"
    tail -n "+$((first_line + 1))" "$log"
}
trap 'finish_install "$LINENO"' EXIT
defaults="$STACK_ROOT/config/install-defaults.env"

if (( SKIP_OPTIONAL )); then warn "MotherDuck and ask_local skipped by --skip-optional" "$retry"; fi
has()   { command -v "$1" >/dev/null 2>&1; }

# Source early so install_cron / prompt_yes_no are available throughout
source "$STACK_ROOT/lib/feature-helpers.sh"
source "$STACK_ROOT/lib/nvidia.sh"
load_install_defaults "$defaults"

# ── Self-update Phase A: pull + re-exec ──────────────────────────────────────
# Skipped when SELF_UPDATED=1 (set before re-exec to prevent infinite loops).
if [[ "$UPDATE" == "1" && "$SELF_UPDATED" != "1" ]]; then
    step "Checking for updates"
    git fetch --quiet origin main
    LOCAL=$(git rev-parse HEAD)
    REMOTE=$(git rev-parse origin/main)
    if [[ "$LOCAL" == "$REMOTE" ]]; then
        ok "Already at HEAD — nothing to pull"
        UPDATE=0
    else
        ok "Updates found ($(git rev-parse --short HEAD)..$(git rev-parse --short origin/main))"
        if ! git pull --ff-only --quiet origin main; then
            fatal "git pull failed — resolve conflicts then re-run" "$retry --update"
        fi
        ok "Pulled to $(git rev-parse --short HEAD)"
        export SELF_UPDATED=1
        exec "$SCRIPT" "$@"
    fi
fi

# ── Self-update Phase B: selective section run (post re-exec) ─────────────────
# Runs when: --update flag set AND SELF_UPDATED=1 (i.e. we just re-exec'd).
if [[ "$UPDATE" == "1" && "$SELF_UPDATED" == "1" ]]; then
    CHANGED=$(git diff ORIG_HEAD HEAD --name-only 2>/dev/null || echo "")
    if [[ -z "$CHANGED" ]]; then
        ok "No file changes detected after pull — nothing to do"
        exit 0
    fi
    SECTIONS=$(detect_changed_sections "$CHANGED")

    # If install.sh itself changed, drop --update and run full install
    if echo "$SECTIONS" | grep -q "^full$"; then
        step "install.sh changed — running full install"
        ARGS_NO_UPDATE=()
        for arg in "$@"; do [[ "$arg" != "--update" ]] && ARGS_NO_UPDATE+=("$arg"); done
        exec "$SCRIPT" "${ARGS_NO_UPDATE[@]}"
    fi

    step "Selective update ($(echo "$SECTIONS" | tr '\n' ' ' | sed 's/ $//'))"
    VENV_BIN="$STACK_ROOT/.venv/bin"

    if echo "$SECTIONS" | grep -q "^uv_sync$"; then
        step "Syncing Python dependencies (pyproject.toml/uv.lock changed)"
        again uv sync --inexact
        ok "Python stack updated"
    fi

    if echo "$SECTIONS" | grep -q "^skills$"; then
        step "Updating skills (global-skills/ changed)"
        bash "$STACK_ROOT/install-reliability.sh" --non-interactive
        ok "Skills updated"
    fi

    if echo "$SECTIONS" | grep -q "^mcp_templates$"; then
        step "Re-rendering mcp-clients/*.json templates"
        MCP_DIR="$STACK_ROOT/mcp-clients"
        for tmpl in "$MCP_DIR"/*.json.tmpl; do
            out="${tmpl%.tmpl}"
            sed -e "s|{{STACK_VENV_BIN}}|$VENV_BIN|g" -e "s|{{EXE}}||g" "$tmpl" > "$out"
            ok "rendered $(basename "$out")"
        done
    fi

    if echo "$SECTIONS" | grep -q "^jdocmunch$"; then
        step "Re-indexing docs (markdown changed)"
        if [ -x "$VENV_BIN/jdocmunch-mcp" ]; then
            "$VENV_BIN/jdocmunch-mcp" index-local --path "$STACK_ROOT" \
                >"$STACK_ROOT/.install-jdm-index.log" 2>&1 \
                && ok "jdocmunch re-indexed" \
                || warn "jdocmunch index failed (see .install-jdm-index.log)" "\"$VENV_BIN/jdocmunch-mcp\" index-local --path \"$STACK_ROOT\""
        fi
    fi

    step "Update complete"
    printf '\nNext steps:\n'
    printf '  1. Open Claude Code (MCP servers only connect inside an active session)\n'
    printf '  2. Run: bash healthcheck.sh\n\n'
    exit 0
fi

# --- 1. Prereqs --------------------------------------------------------------
step "Checking prerequisites"
if ! has python3; then
    fatal "Python 3.11+ not found on PATH" "sudo apt install -y python3 && $retry"
fi
ok "python3 $(python3 -c 'import sys;print(f"{sys.version_info.major}.{sys.version_info.minor}")')"

if ! has uv; then
    step "Installing uv"
    again download_uv
    # shellcheck disable=SC1091
    export PATH="$HOME/.local/bin:$PATH"
    has uv || fatal "uv install succeeded but not on PATH. Open a new shell and re-run." "manual: add the uv binary directory to PATH and reopen your shell"
fi
ok "uv $(uv --version | awk '{print $2}')"

if has node; then
    ok "node $(node --version)"
    SKIP_CONTEXT7=0
else
    warn "Node.js not found. Context7 needs Node 18+." "sudo apt install -y nodejs npm && $retry"
    SKIP_CONTEXT7=1
fi

if has claude; then
    ok "claude CLI found"
    SKIP_CLAUDE_CLI=0
else
    warn "Claude Code CLI not found. Auto-registration skipped." "npm install -g @anthropic-ai/claude-code && $retry"
    SKIP_CLAUDE_CLI=1
fi

# The vendored pysqlite3 wheel (pyproject.toml) covers linux/x86_64 only. Anywhere else
# (e.g. aarch64 Raspberry Pi) `uv sync` builds the PyPI sdist, which compiles against the
# system SQLite and needs a C compiler plus sqlite3.h — fail here, not mid-sync.
if [ "$(uname -s)/$(uname -m)" != "Linux/x86_64" ]; then
    if ! has cc || ! printf '#include <sqlite3.h>\n' | cc -E - >/dev/null 2>&1; then
        fatal "pysqlite3 needs a C compiler and sqlite3.h on $(uname -m)" "sudo apt install -y build-essential libsqlite3-dev && $retry"
    fi
    ok "C compiler and sqlite3.h found (pysqlite3 source build)"
fi

# --- 2. Create venv and install Python stack --------------------------------
step "Creating .venv with uv"
[ -d .venv ] || again uv venv --python 3.11
ok ".venv ready at $STACK_ROOT/.venv"

step "Installing Python stack (jCodeMunch, jDataMunch, jDocMunch)"
# --inexact: don't remove extraneous packages (e.g. langfuse installed by
# install-langfuse.sh). Without this, re-running install.sh after
# install-langfuse.sh silently deletes the Langfuse SDK and breaks the
# Stop hook.
again uv sync --inexact
ok "Python stack installed"

# --- 2b. Patch venv to use pysqlite3 (SQLite 3.51.3) instead of stdlib sqlite3 ---
# SQLite <3.51.3 has a WAL-reset data race bug present since 3.7.0 (2010).
# The uv-managed Python 3.11 has SQLite 3.50.4 statically compiled in.
# pysqlite3 bundles 3.51.3 (the fix). The .pth file applies the swap at every
# venv process startup — covers mine crons, repair script, and MCP server.
# Re-run after any `uv sync --reinstall` that wipes site-packages.
# Asked, not assumed: with UV_PYTHON=3.12 the folder isn't python3.11, and the install stopped here.
SITE_PKGS="$("$STACK_ROOT/.venv/bin/python3" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
step "Wiring pysqlite3 SQLite 3.51.3 patch into venv"
# Check the bundled SQLite version — the PyPI wheel has 3.51.1 (still affected).
# We need >= 3.51.3, so always build from source if the version check fails.
_ver_ok() {  # true when the dotted version in $1 is >= 3.51.3
  "$STACK_ROOT/.venv/bin/python3" -c "
import sys; sys.exit(0 if tuple(int(x) for x in '$1'.split('.')) >= (3,51,3) else 1)" 2>/dev/null
}
# -S skips site-packages (and any .pth patch), so this reads the interpreter's own SQLite.
# Newer uv-managed CPython builds already ship >= 3.51.3; then pysqlite3 is unnecessary.
_stdlib_ver=$("$STACK_ROOT/.venv/bin/python3" -S -c "import sqlite3; print(sqlite3.sqlite_version)" 2>/dev/null || echo "0.0.0")
_psql_ver=$("$STACK_ROOT/.venv/bin/python3" -c "import pysqlite3; print(pysqlite3.sqlite_version)" 2>/dev/null || echo "0.0.0")
_need_build=yes
if _ver_ok "$_stdlib_ver" || _ver_ok "$_psql_ver"; then _need_build=no; fi
if _ver_ok "$_stdlib_ver" && ! _ver_ok "$_psql_ver"; then
  # A pysqlite3 that won't import (e.g. vendored wheel built against a newer glibc) is
  # left in place: uv sync would just reinstall it, and the .pth patch below catches
  # its ImportError and keeps the stdlib module.
  ok "stdlib SQLite $_stdlib_ver already >= 3.51.3 — pysqlite3 not needed"
fi
if [ "$_need_build" = "yes" ] && ! has cc; then
  fatal "pysqlite3 needs a C compiler (cc)" "sudo apt install -y build-essential && $retry"
fi
if [ "$_need_build" = "yes" ]; then
  # pysqlite3 missing or bundles SQLite < 3.51.3 — build from source against 3.51.3
  echo "pysqlite3 SQLite version '$_psql_ver' < 3.51.3 — building from source"
  SQLITE_AMALG_URL="https://www.sqlite.org/2026/sqlite-amalgamation-3510300.zip"
  TMP_SRC=$(mktemp -d)
  again curl -sSL --fail "$SQLITE_AMALG_URL" -o "$TMP_SRC/amalg.zip"
  unzip -j "$TMP_SRC/amalg.zip" "*/sqlite3.c" "*/sqlite3.h" -d "$TMP_SRC/"
  # uv 0.10.9 removed `uv pip download`; fetch the pinned sdist straight from PyPI instead
  # (curl+python3+tar — no uv-subcommand coupling, so it survives future uv bumps).
  # Into a file, not a pipe: a second try would add its answer to the half one of the first.
  again curl -sSL --fail "https://pypi.org/pypi/pysqlite3/0.6.0/json" -o "$TMP_SRC/pypi.json"
  _PYSQLITE_SDIST_URL=$(python3 -c "import sys,json;print(next(u['url'] for u in json.load(sys.stdin)['urls'] if u['packagetype']=='sdist'))" < "$TMP_SRC/pypi.json")
  again curl -sSL --fail "$_PYSQLITE_SDIST_URL" -o "$TMP_SRC/pysqlite3-0.6.0.tar.gz"
  tar xz -C "$TMP_SRC" -f "$TMP_SRC"/pysqlite3-*.tar.gz
  cp "$TMP_SRC/sqlite3.c" "$TMP_SRC/sqlite3.h" "$TMP_SRC/pysqlite3-0.6.0/"
  uv pip install "$TMP_SRC/pysqlite3-0.6.0/" --python "$STACK_ROOT/.venv/bin/python3" --force-reinstall
  rm -rf "$TMP_SRC"
fi
cat > "$SITE_PKGS/_pysqlite3_patch.py" << 'PYEOF'
# WAL data-race fix: swap stdlib sqlite3 for pysqlite3 (SQLite 3.51.3+).
# Applies to every process in this venv at interpreter startup via .pth file.
# Swaps only when pysqlite3 links a NEWER SQLite than stdlib: on aarch64 the PyPI
# sdist builds against the system lib (Debian 13: 3.46.1), which would otherwise
# downgrade a stdlib that already ships 3.53.1.
try:
    import sys
    import sqlite3 as _std
    import pysqlite3 as _psq
    if _psq.sqlite_version_info > _std.sqlite_version_info:
        sys.modules['sqlite3'] = _psq
        sys.modules['sqlite3.dbapi2'] = _psq.dbapi2
except ImportError:
    pass  # graceful fallback if pysqlite3 is ever removed
PYEOF
printf 'import _pysqlite3_patch\n' > "$SITE_PKGS/_pysqlite3_patch.pth"
ACTUAL=$("$STACK_ROOT/.venv/bin/python3" -c "import sqlite3; print(sqlite3.sqlite_version)")
_SRC=$("$STACK_ROOT/.venv/bin/python3" -c "import sqlite3; print('pysqlite3' if sqlite3.__name__ == 'pysqlite3' else 'stdlib')")
ok "sqlite3 in venv now: $ACTUAL (via $_SRC)"

# --- 2c. Provision the dedicated memweave venv (offline ONNX memory store) ---
# memweave runs on its own Python 3.12 venv, isolated from the 3.11 stack venv,
# so its deps (memweave + litellm + sqlite-vec) can't collide with the munch
# servers. sync_memory.sh and the Stop hook hardcode .venv-memweave/bin/python;
# without this the nightly memory sync + every session-end Stop hook die with
# "memweave venv missing". The ONNX MiniLM model is shared with jcodemunch at
# ~/.code-index/models/all-MiniLM-L6-v2, so no extra model download is needed.
# Unlike the §2b pysqlite patch, this is a separate venv `uv sync` never touches.
# TODO: pin memweave to a known-good range once one is chosen — unpinned here to
# match the project's existing loose-dep convention; a breaking major would only
# surface at the import check below (WARN, non-fatal).
step "Provisioning .venv-memweave (offline memory store, Python 3.12)"
[ -d "$STACK_ROOT/.venv-memweave" ] || again uv venv "$STACK_ROOT/.venv-memweave" --python 3.12
# memweave (the library) pulls litellm etc.; the runtime injects OnnxMiniLMProvider
# so no network is hit at query time. onnxruntime/tokenizers/numpy back that provider
# (listed explicitly so they survive even if memweave drops one as a transitive dep).
# mcp backs scripts/memweave/mw_mcp.py (the memory_search/memory_read server); pinned to
# the stack venv's version. All pinned to what dma64 runs (2026-12-06, `uv pip list --python
# .venv-memweave/bin/python`), so a fresh install can't pull a numpy or memweave nobody has tested.
# To upgrade: bump these, re-run this step, and check `just recall-bench --target memory`.
again uv pip install --python "$STACK_ROOT/.venv-memweave/bin/python" \
    memweave==0.2.1 onnxruntime==1.26.0 tokenizers==0.23.1 numpy==2.4.6 mcp==1.27.0
if "$STACK_ROOT/.venv-memweave/bin/python" -c "from memweave import MemWeave, MemoryConfig" 2>/dev/null; then
    ok ".venv-memweave ready (memweave + ONNX provider importable)"
else
    warn ".venv-memweave provisioned but 'from memweave import ...' failed — check the install above" "manual: resolve the memweave import error shown above and rebuild .venv-memweave"
fi

VENV_BIN="$STACK_ROOT/.venv/bin"
declare -A EXE=(
    [jcodemunch]="$VENV_BIN/jcodemunch-mcp"
    [jdatamunch]="$VENV_BIN/jdatamunch-mcp"
    [jdocmunch]="$VENV_BIN/jdocmunch-mcp"
)
for k in "${!EXE[@]}"; do
    if [ -x "${EXE[$k]}" ]; then ok "$k -> ${EXE[$k]}"
    else warn "$k missing at ${EXE[$k]}" "manual: reinstall $k in the environment containing ${EXE[$k]}"
    fi
done

# --- 3. Warm-cache Serena and MotherDuck via uvx ----------------------------
step "Warm-caching Serena"
if uvx --from git+https://github.com/oraios/serena serena --help >/dev/null 2>&1; then
    ok "Serena cached"
else
    warn "Serena warm-cache failed (non-fatal; uvx will retry when invoked)." "uvx --from git+https://github.com/oraios/serena serena --help"
fi

if [ "$SKIP_OPTIONAL" -eq 0 ]; then
    step "Warm-caching mcp-server-motherduck"
    if uvx mcp-server-motherduck --help >/dev/null 2>&1; then
        ok "mcp-server-motherduck cached"
    else
        warn "mcp-server-motherduck warm-cache failed (non-fatal)." "uvx mcp-server-motherduck --help"
    fi
fi

# --- 3b. Configure Serena: disable dashboard browser auto-open --------------
# Serena's default is to open a new browser tab every time its MCP server
# starts -- that's once per Claude Code session. With multiple sessions or
# orphaned Serena processes, the tabs pile up. The dashboard is still
# reachable at http://localhost:24282/dashboard/ (port increments if
# multiple Serena instances are running).
step "Configuring Serena: disable dashboard browser auto-open"
SERENA_CFG="$HOME/.serena/serena_config.yml"
mkdir -p "$(dirname "$SERENA_CFG")"

# Nudge Serena to write its default config if it hasn't yet. `--help`
# exits before config load, so we briefly start the MCP server (stdin
# closed so it exits fast) and let timeout reap it. A Pi 4 needs ~15 s to reach
# the config write; 8 s killed it first and fell through to the stub below.
if [ ! -f "$SERENA_CFG" ]; then
    timeout 60 uvx --from git+https://github.com/oraios/serena \
        serena start-mcp-server --context ide-assistant \
        </dev/null >/dev/null 2>&1 || true
fi

if [ -f "$SERENA_CFG" ]; then
    if grep -qE '^[[:space:]]*web_dashboard_open_on_launch:' "$SERENA_CFG"; then
        sed -i.bak -E 's/^([[:space:]]*web_dashboard_open_on_launch:).*/\1 false/' "$SERENA_CFG"
        rm -f "$SERENA_CFG.bak"
    else
        printf '\nweb_dashboard_open_on_launch: false\n' >> "$SERENA_CFG"
    fi
    # Serena refuses to start without a `projects` key (SerenaConfigError) — repairs
    # stubs written by older installs.
    grep -qE '^projects:' "$SERENA_CFG" || printf '\nprojects: []\n' >> "$SERENA_CFG"
    ok "Serena dashboard auto-open disabled"
else
    cat > "$SERENA_CFG" <<'YML'
# Managed by Uncle J's Refinery install.sh.
# Prevents Serena from auto-opening a browser tab on each MCP session
# start. Dashboard still reachable at http://localhost:24282/dashboard/
# (port increments if multiple Serena instances run concurrently).
web_dashboard_open_on_launch: false
# Required: Serena refuses to start without it.
projects: []
YML
    ok "Serena config stub written"
fi

# --- 4. jcodemunch init (hooks + audit) -------------------------------------
# Refinery registers servers itself. Auto-detection duplicates Codex's managed TOML table.
step "Running jcodemunch-mcp init --yes --hooks --audit --client none"
if [ -x "${EXE[jcodemunch]}" ]; then
    "${EXE[jcodemunch]}" init --yes --hooks --audit --client none 2>&1 | tee "$STACK_ROOT/.install-jcm-init.log" || \
        warn "jcodemunch init returned non-zero (see .install-jcm-init.log)" "\"${EXE[jcodemunch]}\" init --yes --hooks --audit --client none"
fi
# Remove stale Claude registrations from earlier installs that shadow the pinned binary.
claude mcp remove jcodemunch -s local   >/dev/null 2>&1 || true
claude mcp remove jcodemunch -s project >/dev/null 2>&1 || true

# --- 4b. Patch hook commands to use the full venv-binary path ---------------
# `jcodemunch-mcp init --hooks` writes bare `jcodemunch-mcp <subcommand>`
# into ~/.claude/settings.json. Those only resolve if the venv is on PATH,
# which it usually isn't — so every Claude Code tool call prints
# "command not found" for the enforcement hooks. Rewrite to the full
# path so hooks actually fire.
if [ -f "$STACK_ROOT/patch-jcodemunch-hook-paths.py" ]; then
    step "Patching jcodemunch-mcp hook commands to use full binary path"
    if "$VENV_BIN/python" "$STACK_ROOT/patch-jcodemunch-hook-paths.py"; then
        ok "hook paths patched"
    else
        warn "hook path patch failed" "\"$VENV_BIN/python\" \"$STACK_ROOT/patch-jcodemunch-hook-paths.py\""
    fi
else
    warn "patch-jcodemunch-hook-paths.py missing from stack root; hook commands may fail with 'command not found'." "manual: restore patch-jcodemunch-hook-paths.py from the repository"
fi

# --- 4c. Render mcp-clients/*.json from *.json.tmpl -------------------------
# The committed templates use {{STACK_VENV_BIN}} and {{EXE}} placeholders.
# Install-time rendering produces .json files (gitignored) that users can
# paste into their MCP client configs.
step "Rendering mcp-clients/*.json from templates"
MCP_DIR="$STACK_ROOT/mcp-clients"
if ls "$MCP_DIR"/*.json.tmpl >/dev/null 2>&1; then
    for tmpl in "$MCP_DIR"/*.json.tmpl; do
        out="${tmpl%.tmpl}"
        sed -e "s|{{STACK_VENV_BIN}}|$VENV_BIN|g" -e "s|{{EXE}}||g" "$tmpl" > "$out"
        ok "rendered $(basename "$out")"
    done
else
    warn "no *.json.tmpl files in $MCP_DIR; skipping render" "manual: restore the tracked templates under $MCP_DIR"
fi

# --- 4d. jdocmunch index-local (initial doc index) --------------------------
# jdocmunch stores its index in ~/.doc-index/. Without an initial indexing
# run the MCP server starts fine but doc_list_repos returns [] and all
# section-search tools are useless. Re-runs are idempotent — the index is
# rebuilt in place, so this step is safe to re-run on upgrades.
step "Indexing project docs with jdocmunch"
if [ -x "${EXE[jdocmunch]}" ]; then
    if "${EXE[jdocmunch]}" index-local --path "$STACK_ROOT" \
            >"$STACK_ROOT/.install-jdm-index.log" 2>&1; then
        ok "jdocmunch doc index created at ~/.doc-index/"
    else
        warn "jdocmunch index-local failed (see .install-jdm-index.log)" "\"${EXE[jdocmunch]}\" index-local --path \"$STACK_ROOT\""
    fi
else
    warn "jdocmunch-mcp binary not found; skipping doc index" "manual: reinstall jdocmunch-mcp in $VENV_BIN"
fi

# --- 4e. Download bundled ONNX embedding model ------------------------------
# all-MiniLM-L6-v2 runs locally via ONNX Runtime — no API key required.
# Enables semantic (meaning-based) search alongside BM25/AST.
# Re-runs are idempotent: download-model skips if model already present.
step "Downloading bundled ONNX embedding model (all-MiniLM-L6-v2)"
if [ -x "${EXE[jcodemunch]}" ]; then
    if "${EXE[jcodemunch]}" download-model \
            >"$STACK_ROOT/.install-embed-model.log" 2>&1; then
        ok "embedding model ready at ~/.code-index/models/all-MiniLM-L6-v2"
    else
        warn "download-model failed (see .install-embed-model.log)" "\"${EXE[jcodemunch]}\" download-model"
    fi
    write_env_var "$STACK_ROOT/.env" "JCODEMUNCH_EMBED_MODEL" "all-MiniLM-L6-v2"
    ok "JCODEMUNCH_EMBED_MODEL=all-MiniLM-L6-v2 set in .env"
fi

step "Pinning jcodemunch embedding canary"
if bash "$STACK_ROOT/scripts/pin-canary.sh"; then
    ok "embedding canary pinned"
else
    warn "embedding canary pin failed (non-fatal)" "bash \"$STACK_ROOT/scripts/pin-canary.sh\""
fi

# --- 5. Optional auto-registration with Claude Code -------------------------
# Note: `claude mcp add -s user <name>` silently skips when the name is
# already registered. `jcodemunch-mcp init` registers itself as
# `uvx jcodemunch-mcp` at *local* scope, which wins over user scope —
# so we must clear all three scopes before re-adding at user scope.
# Otherwise the uvx version keeps overriding the venv-pinned binary.
# The new one is first added under a trial name: if that is refused, the working one stays.
mcp_failed=0
mcp_add() {
    local name="$1" trial="$1-install-trial" by_hand; shift
    by_hand="claude mcp add -s user $name$(printf ' %q' "$@")"
    claude mcp remove -s user "$trial" >/dev/null 2>&1 || true
    if ! claude mcp add -s user "$trial" "$@" >/dev/null; then
        warn "could not register $name; what was registered before is unchanged" "$by_hand"
        mcp_failed=1
        return 0
    fi
    claude mcp remove -s user    "$trial" >/dev/null 2>&1 || true
    claude mcp remove -s local   "$name" >/dev/null 2>&1 || true
    claude mcp remove -s project "$name" >/dev/null 2>&1 || true
    claude mcp remove -s user    "$name" >/dev/null 2>&1 || true
    if ! claude mcp add -s user "$name" "$@"; then
        warn "$name is now missing: its new registration failed" "$by_hand"
        mcp_failed=1
    fi
}
if [ "$AUTO_REGISTER" -eq 1 ] && [ "$SKIP_CLAUDE_CLI" -eq 0 ]; then
    step "Registering MCP servers with Claude Code (user scope)"
    mcp_add jcodemunch "${EXE[jcodemunch]}"
    mcp_add jdatamunch "${EXE[jdatamunch]}"
    mcp_add jdocmunch  "${EXE[jdocmunch]}"
    mcp_add serena -- uvx --from git+https://github.com/oraios/serena serena start-mcp-server --context ide-assistant
    [ "$SKIP_CONTEXT7" -eq 0 ] && mcp_add context7 -- npx -y "@upstash/context7-mcp"
    [ "$SKIP_OPTIONAL" -eq 0 ] && mcp_add duckdb -- uvx mcp-server-motherduck --db-path :memory: --read-write --allow-switch-databases
    # No -e env: the backend is per host, in config/ask_local.env (default Ollama on :11434).
    [ "$SKIP_OPTIONAL" -eq 0 ] && mcp_add ask_local -- "$VENV_BIN/python" "$STACK_ROOT/scripts/ask_local/server.py"
    mcp_add memweave -- "$STACK_ROOT/.venv-memweave/bin/python" "$STACK_ROOT/scripts/memweave/mw_mcp.py"
    # Stdlib + mcp only; writes under ~/.live-preview, serves on 127.0.0.1.
    mcp_add live_preview -- "$VENV_BIN/python" "$STACK_ROOT/scripts/live_preview/server.py"
    # Offload to agy/Gemini, Heretic, an OpenAI-compatible API, ComfyUI and TTS from any project.
    mcp_add delegate -- "$VENV_BIN/python" "$STACK_ROOT/scripts/delegate/server.py"
    (( mcp_failed )) || ok "Registered. Verify with: claude mcp list"
fi

# --- 5a-2. ask_local backend: whichever config/ask_local.env names -----------
# openai → llama-heretic; otherwise Ollama + its default model (first run pulls several GB).
if (( ! SKIP_OPTIONAL )); then
    step "Starting ask_local's backend (config/ask_local.env; default Ollama)"
fi
if (( ! SKIP_OPTIONAL )) && ! has_nvidia_display; then
    warn "ask_local skipped: no NVIDIA hardware detected" "manual: run ask-local-up.sh on an NVIDIA host" --once
elif (( ! SKIP_OPTIONAL )) && ! nvidia-smi >/dev/null 2>&1; then
    warn "NVIDIA hardware detected but nvidia-smi failed" "manual: repair the NVIDIA driver, then run bash \"$STACK_ROOT/scripts/ask-local-up.sh\""
elif [ "$SKIP_OPTIONAL" -eq 0 ] && has docker; then
    if bash "$STACK_ROOT/scripts/ask-local-up.sh"; then
        ok "ask_local backend ready"
    else
        warn "ask_local backend not ready" "bash \"$STACK_ROOT/scripts/ask-local-up.sh\""
    fi
elif [ "$SKIP_OPTIONAL" -eq 0 ]; then
    warn "docker not found — ask_local backend skipped" "sudo apt install -y docker.io && $retry"
fi

# --- 5b. MCP server startup timeout ----------------------------------------
# Claude Code honors MCP_TIMEOUT from its settings.json env block. Set it
# here so first-run cold starts (uvx fetches, npx resolves) don't race the
# default 30s timeout — especially relevant for Serena and MotherDuck which
# can take 40-50s on their first invocation.
step "Setting MCP_TIMEOUT in ~/.claude/settings.json"
CLAUDE_DIR="${CLAUDE_HOME:-$HOME/.claude}"
mkdir -p "$CLAUDE_DIR"
[ -f "$CLAUDE_DIR/settings.json" ] || echo '{}' > "$CLAUDE_DIR/settings.json"
python3 - <<'PY'
import json, os
from pathlib import Path
p = Path(os.path.expanduser(os.environ.get("CLAUDE_HOME") or "~/.claude")) / "settings.json"
d = json.loads(p.read_text())
env = d.setdefault("env", {})
if env.get("MCP_TIMEOUT") != "60000":
    env["MCP_TIMEOUT"] = "60000"
    p.write_text(json.dumps(d, indent=2))
    print("    OK  MCP_TIMEOUT=60000 set in settings.json env block")
else:
    print("    OK  MCP_TIMEOUT already 60000 in settings.json env block")
PY

# --- 5b2. Invention folder guard --------------------------------------------
step "Installing invention-guard PreToolUse hook"
# One helper for install and `refinery-doctor --fix --check invention-guard`, so they can't drift.
# It never deletes a regular file at the link path or rewrites an unparseable settings.json:
# those print blocked/unreadable and this step warns instead of aborting the installer.
_ig_state=$(CLAUDE_HOME="$CLAUDE_DIR" python3 "$STACK_ROOT/scripts/invention_guard_install.py" install) || true
if [ "$_ig_state" = installed ]; then
    ok "invention-guard wired into settings.json"
else
    warn "invention-guard not installed (${_ig_state:-helper failed}) — see docs/RUNBOOKS.md, Invention guard" "manual: follow the Invention guard repair steps in docs/RUNBOOKS.md"
fi

# --- 5b3. Action guard ------------------------------------------------------
step "Installing action-guard PreToolUse hook"
# One helper for install and `refinery-doctor --fix --check action-guard`, so they can't drift.
# It never deletes a regular file at the link path or rewrites an unparseable settings.json:
# those print blocked/unreadable and this step warns instead of aborting the installer.
_ag_state=$(CLAUDE_HOME="$CLAUDE_DIR" python3 "$STACK_ROOT/scripts/action_guard_install.py" install) || true
if [ "$_ag_state" = installed ]; then
    ok "action-guard wired into settings.json"
else
    warn "action-guard not installed (${_ag_state:-helper failed}) — see docs/RUNBOOKS.md, Action guard" "manual: follow the Action guard repair steps in docs/RUNBOOKS.md"
fi

# --- 5c. Maintenance jobs ---------------------------------------------------
# Windows has no cron daemon, so the block below registers nothing there and the
# maintenance jobs simply never run — with no warning, because `install_cron`'s
# failure is not fatal. Task Scheduler is the equivalent; scripts/win/schedule-tasks.sh
# registers the same four jobs under the same names so healthcheck.sh can probe
# either scheduler. See docs/WINDOWS-PORT.md.
mkdir -p "$STACK_ROOT/state"
case "$(uname -s 2>/dev/null || echo unknown)" in
  MINGW*|MSYS*|CYGWIN*)
    step "Registering maintenance jobs with Task Scheduler"
    if bash "$STACK_ROOT/scripts/win/schedule-tasks.sh"; then
        ok "Task Scheduler jobs registered"
    else
        warn "Task Scheduler registration failed — run scripts/win/schedule-tasks.sh manually" "bash \"$STACK_ROOT/scripts/win/schedule-tasks.sh\""
    fi
    ;;
  *)
step "Setting up maintenance cron jobs"
# A crontab that can't be written used to end the whole install here (set -e on `crontab -`): skip only this
# step, say why, and go on (tc-vmh-02 hand-back, bug 3).
if ! bash "$STACK_ROOT/scripts/check-crontab.sh"; then
    warn "cron jobs NOT registered: fix crontab (above), then re-run ./install.sh" "manual: resolve the crontab error above, then run $retry"
else
for entry in \
    "uncle-j-venv-sync|20 0 * * * PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin python3 $STACK_ROOT/scripts/venv_sync.py >> $STACK_ROOT/state/venv-sync.log 2>&1" \
    "uncle-j-jcodemunch-reindex|0 1 * * * PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin bash $STACK_ROOT/scripts/jcodemunch-reindex.sh >> $STACK_ROOT/state/jcodemunch-reindex.log 2>&1" \
    "uncle-j-auto-maintain|0 3 * * * PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin CLAUDE_BIN=$HOME/.local/bin/claude bash $STACK_ROOT/scripts/auto-maintain.sh >> $STACK_ROOT/state/auto-maintain.log 2>&1" \
    "uncle-j-jdocmunch-reindex|30 1 * * * PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin bash $STACK_ROOT/scripts/jdocmunch-reindex.sh >> $STACK_ROOT/state/jdocmunch-reindex.log 2>&1" \
    "uncle-j-healthcheck-notify|0 7 * * * bash $STACK_ROOT/scripts/healthcheck-notify.sh >> $STACK_ROOT/state/healthcheck-notify.log 2>&1" \
    "uncle-j-agy-scratch-clean|45 4 * * * python3 \"$STACK_ROOT/scripts/agy-scratch-clean.py\" >> \"$STACK_ROOT/state/agy-scratch-clean.log\" 2>&1" \
    "uncle-j-gpu-watch|*/5 * * * * PATH=/usr/local/bin:/usr/bin:/bin flock -n $STACK_ROOT/state/gpu-watch.lock python3 $STACK_ROOT/scripts/gpu_watch.py --cron >> $STACK_ROOT/state/gpu-watch.log 2>&1" \
    "uncle-j-memweave-sync|30 2 * * * nice -n 19 bash $STACK_ROOT/scripts/memweave/sync_memory.sh --all >> $STACK_ROOT/state/memweave-sync.log 2>&1"
do
    tag="${entry%%|*}"
    line="${entry#*|}"
    install_cron "$tag" "$line"
    ok "cron registered: $tag"
done
fi

# Real-time reindex between the nightly crons. jcodemunch writes and enables its own
# systemd user unit (~/.config/systemd/user/jcodemunch-watch.service); linger keeps it
# running while logged out. Both non-fatal: WSL/containers often lack a user bus.
step "Installing jcodemunch-watch (inotify reindex daemon)"
if systemctl --user show-environment >/dev/null 2>&1; then
    if "$VENV_BIN/jcodemunch-mcp" watch-install >/dev/null 2>&1 \
        && [ "$(systemctl --user is-active jcodemunch-watch 2>/dev/null)" = "active" ]; then
        ok "jcodemunch-watch.service active"
    else
        warn "jcodemunch-watch install failed" "\"$VENV_BIN/jcodemunch-mcp\" watch-install"
    fi
    # id -un, not $USER: cron and bare containers leave USER unset, and set -u would end the install here.
    if loginctl enable-linger "$(id -un)" >/dev/null 2>&1; then
        ok "linger enabled — watch daemon survives logout"
    else
        warn "could not enable linger — daemon stops at logout" "sudo loginctl enable-linger \"$(id -un)\""
    fi
else
    warn "no systemd user session — skipping jcodemunch-watch (nightly cron still reindexes)" "manual: start a systemd user session and run $VENV_BIN/jcodemunch-mcp watch-install"
fi
    ;;
esac

# --- 5d. Skills (reliability layer) ----------------------------------------
step "Installing global skills (reliability layer)"
bash "$STACK_ROOT/install-reliability.sh" --non-interactive
ok "skills installed"

# --- 5e. jcodemunch index ---------------------------------------------------
step "Indexing repo with jcodemunch"
if bash "$STACK_ROOT/scripts/jcodemunch-reindex.sh"; then
    ok "jcodemunch index up to date"
else
    warn "jcodemunch reindex failed — index may be stale (non-fatal)" "bash \"$STACK_ROOT/scripts/jcodemunch-reindex.sh\""
fi

# --- 6. Next-step guidance --------------------------------------------------
step "Next steps"
# --- 6b. Install routing policy (CLAUDE.md) ---------------------------------
step "Installing retrieval routing policy (CLAUDE.md)"
_CLAUDE_SRC="$STACK_ROOT/CLAUDE.md"
_CLAUDE_DEST="$HOME/.claude/CLAUDE.md"
_DOCTOR="$STACK_ROOT/scripts/refinery-doctor.sh"
mkdir -p "$HOME/.claude"

# NEVER `cp "$_CLAUDE_SRC" "$_CLAUDE_DEST"` here. The installed copy legitimately
# holds content that exists in NO other file: features/dreaming/dream.sh appends a
# "## Dreaming Notes (auto-generated)" section to ~/.claude/CLAUDE.md only, never to
# the repo copy. A wholesale copy deletes it silently.
#
# This is not a hypothetical. That is exactly how the global-only "Docker Port
# Registry" section was lost — scripts/audit/components.json still lists it as a
# routing-policy heading, and it now appears zero times in either file.
#
# refinery-doctor.sh owns the safe merge (repo policy prefix + the installed copy's
# Dreaming Notes tail) and owns the marker string. Delegating keeps that marker in two
# files instead of three; a third copy here would rot out of sync and silently restore
# the whole-file comparison it was written to avoid.
if [ -f "$_DOCTOR" ]; then
    if [ -f "$_CLAUDE_DEST" ] && ! diff -q "$_CLAUDE_SRC" "$_CLAUDE_DEST" >/dev/null 2>&1; then
        _BACKUP="$_CLAUDE_DEST.bak.$(date +%Y%m%d%H%M%S)"
        cp "$_CLAUDE_DEST" "$_BACKUP"
        ok "backed up existing CLAUDE.md → $(basename "$_BACKUP")"
    fi
    # Status must be captured, not propagated: under `set -e` an unguarded failure would
    # abort the installer here and skip every section below. refinery-doctor --fix exits
    # 0 when its fix held (it re-checks after applying) and 1 when something is still
    # pending or a fix step failed (2026-12-18; before that 1 also meant "applied").
    _doctor_rc=0
    bash "$_DOCTOR" --fix --check claude-md-sync || _doctor_rc=$?
    case "$_doctor_rc" in
        0) ok "routing policy in sync → $_CLAUDE_DEST (Dreaming Notes preserved)" ;;
        *) warn "refinery-doctor exited $_doctor_rc — routing policy NOT in sync" "bash \"$_DOCTOR\" --fix --check claude-md-sync" ;;
    esac
    for _doctor_check in jcodemunch-sessionstart keybindings context-pct; do
        _doctor_rc=0
        bash "$_DOCTOR" --fix --check "$_doctor_check" || _doctor_rc=$?
        case "$_doctor_rc" in
            0) ;;
            *) warn "refinery-doctor exited $_doctor_rc — check $_doctor_check still pending" "bash \"$_DOCTOR\" --fix --check \"$_doctor_check\"" ;;
        esac
    done
else
    # No doctor: install only when there is nothing to destroy. Falling back to a
    # wholesale copy would reintroduce the exact data loss described above.
    if [ ! -f "$_CLAUDE_DEST" ]; then
        cp "$_CLAUDE_SRC" "$_CLAUDE_DEST"
        ok "routing policy installed → $_CLAUDE_DEST"
    else
        warn "$_DOCTOR missing — left $_CLAUDE_DEST alone to avoid discarding Dreaming Notes" "manual: restore $_DOCTOR from the repository"
    fi
fi

# --- 6b2. dcup (Docker port registry) + its PreToolUse guard ----------------
# Vendored in features/dcup/. Links ~/.local/bin/dcup and registers a hook that blocks
# `docker compose up` / `docker run -p HOST:...` that skip the registry. Idempotent.
step "Installing dcup (Docker port registry) and its guard hook"
if bash "$STACK_ROOT/features/dcup/install.sh"; then
    ok "dcup installed (restart Claude Code to load the hook)"
else
    warn "dcup install failed" "bash \"$STACK_ROOT/features/dcup/install.sh\""
fi

# --- 6b3. tool recipes: inbox notice + global justfile -------------------------
# A SessionStart hook shows the project's inbox notes and keeps ~/.config/just/justfile
# current, so `just -g <project> <recipe>` works from any folder. docs/TOOLS-STANDARD.md.
step "Installing tool recipes (inbox notice, global justfile)"
if ! command -v just >/dev/null 2>&1; then
    warn "just not installed — cannot register tool recipes" "sudo apt install -y just && bash \"$STACK_ROOT/features/tool-recipes/install.sh\""
elif bash "$STACK_ROOT/features/tool-recipes/install.sh"; then
    ok "tool recipes installed (just -g tools <word> finds a recipe in any project)"
else
    warn "tool recipes install failed" "bash \"$STACK_ROOT/features/tool-recipes/install.sh\""
fi

# --- 6b4/6b5. product-quality + prompt-triggers hooks (QF Stage 4) -----------
# Both feature installers edit $HOME/.claude/settings.json idempotently (strip their own
# marker, re-append, atomic write with a .bak). Skipped where they would wire the wrong place:
# Windows (scripts/win/ has no dispatcher for these hooks yet) and a CLAUDE_HOME that isn't
# $HOME/.claude (the feature installers don't honour CLAUDE_HOME).
_feat_skip=""
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) _feat_skip="Windows: these hooks have no win dispatcher yet" ;; esac
if [ -z "$_feat_skip" ] && [ -n "${CLAUDE_HOME:-}" ] && [ "$(cd "$CLAUDE_HOME" 2>/dev/null && pwd -P)" != "$(cd "$HOME/.claude" 2>/dev/null && pwd -P)" ]; then
    _feat_skip="CLAUDE_HOME differs from \$HOME/.claude"
fi
for _feat in product-quality prompt-triggers; do
    step "Installing $_feat hooks"
    if [ -n "$_feat_skip" ]; then
        warn "skipped $_feat hooks ($_feat_skip)" "bash \"$STACK_ROOT/features/$_feat/install.sh\""
    elif bash "$STACK_ROOT/features/$_feat/install.sh"; then
        ok "$_feat hooks installed"
    else
        warn "$_feat install failed" "bash \"$STACK_ROOT/features/$_feat/install.sh\""
    fi
done

# --- 6c. Wire git post-merge hook ------------------------------------------
step "Optional features"
# Matches healthcheck.sh dreaming_state's not-set-up branch. DREAMING_ENABLED=0
# requires an existing dreaming.env, which already suppresses this warning.
if [ ! -f "$STACK_ROOT/state/dreaming.env" ] &&
    ! grep -qxF dreaming "$STACK_ROOT/state/disabled-features" 2>/dev/null; then
    warn "dreaming not installed (optional nightly synthesis)" "bash \"$STACK_ROOT/features/dreaming/install.sh\"" --once
fi
# model-fit: shortlist local LLMs for this machine (whichllm, no download, no bench).
# Default n, so CI, --yes and --non-interactive installs are unchanged.
if (( ! SKIP_OPTIONAL )) &&
    prompt_yes_no "Pick a local LLM that fits this machine (model-fit shortlist, no download)?" "${MODEL_FIT:-n}"; then
    _mf_rc=0
    "$VENV_BIN/python" "$STACK_ROOT/scripts/model_fit.py" --no-bench || _mf_rc=$?
    case "$_mf_rc" in
        0) ok "model-fit report written to state/model-fit/" ;;
        1) warn "model-fit: no model fits this machine" "just model-fit" ;;
        *) warn "model-fit failed (rc $_mf_rc)" "just model-fit" ;;
    esac
fi
echo ""
if [[ -d "$STACK_ROOT/.git" ]]; then
    _HOOK_SRC="$STACK_ROOT/scripts/post-merge-hook.sh"
    _HOOK_DEST="$STACK_ROOT/.git/hooks/post-merge"
    if prompt_yes_no "Wire git post-merge hook (reindexes and alerts after git pull)?" "${WIRE_POST_MERGE:-y}"; then
        if [[ "$_HOOK_DEST" -ef "$_HOOK_SRC" ]]; then
            if chmod +x "$_HOOK_SRC"; then
                ok "post-merge hook already installed"
            else
                warn "could not make post-merge hook executable: $_HOOK_SRC" "chmod +x \"$_HOOK_SRC\""
            fi
        elif [[ -e "$_HOOK_DEST" || -L "$_HOOK_DEST" ]]; then
            warn "existing post-merge hook preserved: $_HOOK_DEST" "manual: integrate $_HOOK_SRC into $_HOOK_DEST"
        elif chmod +x "$_HOOK_SRC" && ln -sT "$_HOOK_SRC" "$_HOOK_DEST"; then
            ok "post-merge hook installed"
        else
            warn "could not install post-merge hook: $_HOOK_DEST" "manual: restore $_HOOK_SRC and check write access to the hooks directory"
        fi
    else
        warn "post-merge hook declined" "bash \"$SCRIPT\""
    fi

    # Pre-commit hook (always installed — not optional): session-end documentation
    # gate, then the jscrub invisible-Unicode scan of staged files (report-only).
    _PRECOMMIT_SRC="$STACK_ROOT/scripts/pre-commit.sh"
    _PRECOMMIT_DEST="$STACK_ROOT/.git/hooks/pre-commit"
    chmod +x "$_PRECOMMIT_SRC" "$STACK_ROOT/scripts/session-end-check.sh" \
        "$STACK_ROOT/scripts/jscrub/precommit-scan.sh"
    ln -sfn "$_PRECOMMIT_SRC" "$_PRECOMMIT_DEST"
    ok "pre-commit hook installed (session-end docs gate + jscrub staged scan)"

    # Pre-push hook (q70, always installed): runs the push tests for pushes made from
    # scripts, which the Claude PreToolUse gate never sees. An existing different
    # pre-push hook is kept, with a warning.
    _PREPUSH_SRC="$STACK_ROOT/scripts/git_prepush_tests.py"
    _PREPUSH_DEST="$STACK_ROOT/.git/hooks/pre-push"
    if [[ "$_PREPUSH_DEST" -ef "$_PREPUSH_SRC" ]]; then
        ok "pre-push hook already installed (push tests)"
    elif [[ -e "$_PREPUSH_DEST" || -L "$_PREPUSH_DEST" ]]; then
        warn "existing pre-push hook preserved: $_PREPUSH_DEST (push tests NOT wired; see docs/RUNBOOKS.md)" "manual: integrate $_PREPUSH_SRC into $_PREPUSH_DEST"
    elif chmod +x "$_PREPUSH_SRC" && ln -sT "$_PREPUSH_SRC" "$_PREPUSH_DEST"; then
        ok "pre-push hook installed (push tests)"
    else
        warn "could not install pre-push hook: $_PREPUSH_DEST" "manual: restore $_PREPUSH_SRC and check write access to the hooks directory"
    fi
else
    warn "skipped Git hooks (.git directory absent); run in a full clone" "manual: run the installer from a full Git clone with a .git directory"
fi

_tg_configured=0
[[ -f "$STACK_ROOT/.env" ]] && grep -q "TELEGRAM_BOT_TOKEN=" "$STACK_ROOT/.env" && _tg_configured=1
if [[ "$_tg_configured" -eq 1 ]]; then
    if prompt_yes_no "Telegram already configured. Overwrite existing credentials?" "${OVERWRITE_TELEGRAM:-n}"; then
        if (( NON_INTERACTIVE )) && [[ -z "${TELEGRAM_BOT_TOKEN:-}" || -z "${TELEGRAM_CHAT_ID:-}" ]]; then
            warn "Telegram token or chat ID missing" "bash \"$STACK_ROOT/features/stack-alerts/install.sh\""
        else
            bash "$STACK_ROOT/features/stack-alerts/install.sh" || warn "Telegram setup failed" "bash \"$STACK_ROOT/features/stack-alerts/install.sh\""
        fi
    else
        ok "Keeping existing Telegram credentials"
    fi
fi

# --- 6d. Context7 API key (optional, higher rate limits) --------------------
if (( ! SKIP_CONTEXT7 && NON_INTERACTIVE && ! YES )); then
    warn "Context7 key setup skipped by --non-interactive" "bash \"$SCRIPT\""
elif (( ! SKIP_CONTEXT7 )); then
    _claude_env="$CLAUDE_DIR/.env"
    if [[ -f "$_claude_env" ]] && grep -q "^CONTEXT7_API_KEY=" "$_claude_env"; then
        ok "Context7 API key already configured"
    elif [[ -f "$STACK_ROOT/context7.key" ]]; then
        _c7_key="$(cat "$STACK_ROOT/context7.key")"
        mkdir -p "$(dirname "$_claude_env")"
        write_env_var "$_claude_env" "CONTEXT7_API_KEY" "$_c7_key"
        ok "Context7 API key loaded from context7.key → $_claude_env"
    else
        echo ""
        echo "  Context7 provides version-pinned library docs (React, FastAPI, etc.)"
        echo "  in Claude's context. A free API key raises the rate limit."
        echo "  Get one at: https://context7.com/dashboard"
        echo ""
        prompt_value "Context7 API key (press Enter to skip)" "${CONTEXT7_API_KEY:-}" _c7_key secret
        if [[ -n "$_c7_key" ]]; then
            mkdir -p "$(dirname "$_claude_env")"
            write_env_var "$_claude_env" "CONTEXT7_API_KEY" "$_c7_key"
            ok "CONTEXT7_API_KEY written to $_claude_env"
        elif (( ! NON_INTERACTIVE )); then
            ok "Context7 API key skipped"
        else
            warn "Context7 API key missing; set CONTEXT7_API_KEY in $defaults or run interactively" "bash \"$SCRIPT\""
        fi
    fi
fi

cat <<EOF

Installed. What to do now:

1. Paste the MCP config fragment into your client:
     Claude Desktop  -> mcp-clients/claude-desktop-config-fragment.json
     Claude Code     -> MCP servers already registered (restart Claude Code to connect)
     Cursor          -> mcp-clients/cursor-mcp.json
     Windsurf        -> mcp-clients/windsurf-mcp.json

2. Build the memweave memory store (offline, cross-project):
     bash $STACK_ROOT/scripts/memweave/sync_memory.sh --all
     # query it:  $STACK_ROOT/.venv-memweave/bin/python $STACK_ROOT/scripts/memweave/mw_search.py "query"

3. Sanity-check:
     ./verify.sh

4. Get free Context7 API key (optional, higher rate limits):
     https://context7.com/dashboard  -> put CONTEXT7_API_KEY=... in ~/.claude/.env

EOF

# MCP servers need a Claude restart to reconnect — skip the live-session
# connectivity check here and tell the user to run it after restart.
cat <<'EOF'

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  INSTALL COMPLETE — one step required:

  MCP servers were registered. Restart Claude Code,
  then run the healthcheck to confirm everything is OK:

      bash healthcheck.sh

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
EOF
