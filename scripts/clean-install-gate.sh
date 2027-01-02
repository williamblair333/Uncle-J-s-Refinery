#!/usr/bin/env bash
# clean-install-gate.sh — run the real ./install.sh on a machine that has never seen
# this repo (a fresh debian:bookworm-slim container) and check what it registered.
#
# Claude Code isn't in the container, so a `claude` shim on PATH records every call
# (`mcp add`, `mcp remove`, `plugin ...`) and exits 0. The gate then asserts on that
# record plus the venvs, binaries and ~/.claude files install.sh is meant to leave.
# The uv cache is a host volume, so the second run reuses downloaded wheels (the
# "cached wheel set"); network is still required for git deps, uv itself and the
# ONNX model.
#
# Usage:
#   bash scripts/clean-install-gate.sh            # gate HEAD (what a clean clone gets)
#   bash scripts/clean-install-gate.sh --worktree # gate tracked + untracked files as on disk
#   bash scripts/clean-install-gate.sh --here [BASE]  # CI: gate HEAD in this throwaway container, no docker;
#                                                 # with BASE, only if install, hook or settings files changed
#   GATE_IMAGE=ubuntu:24.04 bash scripts/clean-install-gate.sh
#   GATE_SHIM_PLUGIN_FAIL=1 bash scripts/clean-install-gate.sh   # red check: plugin installs fail, so must the gate
#
# A pass for HEAD is recorded in state/clean-install-gate.json. scripts/agit_handoff.py and
# scripts/gitea_pr.py ask for it when a branch changes install, hook or settings files.
#
# Last stdout line: GATE: pass (<n> s)  |  GATE: fail — <reasons>
# Full log: state/clean-install-gate.log. Exit 0 pass, 1 fail, 2 could not run.

set -uo pipefail

# Give way to the desktop: indexing takes over three cores. Here, so that it holds inside the container too; docker's
# own --cpu-shares does nothing on a kernel with the PDS scheduler (Liquorix).
renice -n 10 -p $$ >/dev/null 2>&1 || true

# ── inside the container ─────────────────────────────────────────────────────
if [[ "${1:-}" == "--inside" ]]; then
    set -e
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq >/dev/null
    # PRODUCT.md's users already have git, Python 3.11+ and a C toolchain is the
    # documented fallback for the pysqlite3 build; cron supplies `crontab`.
    apt-get install -y -qq python3 git curl ca-certificates jq cron build-essential \
        >/dev/null
    # The uv cache is the host volume the previous run chowned back to the host user;
    # git (inside uv's git cache) refuses a repo owned by another uid ("dubious
    # ownership"), so every run after the first failed. Take it back for this run.
    chown -R 0:0 /root/.cache/uv
    mkdir -p /root/Uncle-J-s-Refinery
    tar -xf /gate/src.tar -C /root/Uncle-J-s-Refinery
    cd /root/Uncle-J-s-Refinery
    git init -q && git -c user.email=gate@local -c user.name=gate add -A \
        && git -c user.email=gate@local -c user.name=gate commit -qm gate

    # `plugin install` writes installed_plugins.json the way the real CLI does (version 2; per plugin a list of
    # {scope, installPath, version, installedAt, lastUpdated}), because install-reliability.sh reads that file back
    # to decide whether the install registered. GATE_SHIM_PLUGIN_FAIL=1 makes it fail like a broken install (the
    # red check: the gate must then fail).
    cat > /usr/local/bin/claude <<'SHIM'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${GATE_DIR:-/gate}/claude-calls.log"
if [[ "${1:-} ${2:-}" == "plugin install" ]]; then
    [[ "${GATE_SHIM_PLUGIN_FAIL:-0}" == 1 ]] && { echo "shim: plugin install failed (GATE_SHIM_PLUGIN_FAIL)" >&2; exit 1; }
    python3 - "$3" "$@" <<'PY'
import json, os, sys, time
name, args = sys.argv[1], sys.argv[2:]
scope = args[args.index("--scope") + 1] if "--scope" in args else "user"
plugin, _, market = name.partition("@")
home = os.environ.get("CLAUDE_HOME") or os.path.join(os.path.expanduser("~"), ".claude")
path = os.path.join(home, "plugins", "installed_plugins.json")
os.makedirs(os.path.dirname(path), exist_ok=True)
try:
    data = json.load(open(path))
except (OSError, ValueError):
    data = {"version": 2, "plugins": {}}
now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
entries = [e for e in data.setdefault("plugins", {}).get(name, []) if e.get("scope") != scope]
entries.append({"scope": scope, "installPath": os.path.join(home, "plugins", "cache", market, plugin, "0.0.0-gate"),
                "version": "0.0.0-gate", "installedAt": now, "lastUpdated": now})
data["plugins"][name] = entries
json.dump(data, open(path, "w"), indent=2)
PY
    exit $?
fi
exit 0
SHIM
    chmod +x /usr/local/bin/claude
    : > /gate/claude-calls.log

    start=$(date +%s)
    set +e
    ./install.sh --non-interactive --skip-optional </dev/null
    rc=$?
    set -e
    echo "INSTALL_RC=$rc INSTALL_SECONDS=$(( $(date +%s) - start ))" > /gate/result

    fails=()
    [[ $rc -eq 0 ]] || fails+=("install.sh exited $rc")
    for s in jcodemunch jdatamunch jdocmunch serena memweave live_preview; do
        grep -qE "^mcp add -s user $s( |$)" /gate/claude-calls.log \
            || fails+=("no 'claude mcp add -s user $s'")
    done
    for b in jcodemunch-mcp jdatamunch-mcp jdocmunch-mcp; do
        [[ -x .venv/bin/$b ]] || fails+=(".venv/bin/$b missing")
    done
    .venv/bin/jcodemunch-mcp --help >/dev/null 2>&1 || fails+=("jcodemunch-mcp --help failed")
    .venv-memweave/bin/python -c "from memweave import MemWeave" 2>/dev/null \
        || fails+=("memweave not importable in .venv-memweave")
    [[ -s /root/.claude/CLAUDE.md ]] || fails+=("~/.claude/CLAUDE.md not installed")
    compgen -G "/root/.claude/skills/*" >/dev/null || fails+=("no skills in ~/.claude/skills")
    [[ -f /root/.claude/settings.json ]] || fails+=("~/.claude/settings.json missing")
    for p in superpowers@claude-plugins-official ralph-loop@claude-code-plugins; do
        n=$(jq -r --arg p "$p" '(.plugins[$p] // []) | map(select(.scope == "user")) | length' \
            /root/.claude/plugins/installed_plugins.json 2>/dev/null || echo 0)
        [[ "${n:-0}" -gt 0 ]] || fails+=("plugin $p not registered at user scope")
    done
    printf '%s\n' "${fails[@]}" > /gate/fails
    # Hand the shared dirs back to the host user so cleanup and the next run work.
    chown -R "${HOST_UID:-0}:${HOST_GID:-0}" /gate /root/.cache/uv 2>/dev/null || true
    exit 0
fi

# ── on the host ──────────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
IMAGE="${GATE_IMAGE:-debian:bookworm-slim}"
CACHE="${GATE_CACHE:-$HOME/.cache/uncle-j-install-gate}"
LOG="$REPO_ROOT/state/clean-install-gate.log"
REPORT="$REPO_ROOT/state/clean-install-gate.json"

here=0
if [[ "${1:-}" == "--here" ]]; then
    # The installer writes into /root and /usr/local: only a container that is thrown away may run it.
    [[ "${CLEAN_GATE_THROWAWAY:-}" == 1 && "${CI:-}" == true && -f "${GATE_DOCKERENV:-/.dockerenv}" ]] \
        || { echo "GATE: blocked — --here needs CLEAN_GATE_THROWAWAY=1, CI=true and a container"; exit 2; }
    here=1
    # An unknown BASE counts as "changed": a check that can't tell must run.
    # --no-renames: otherwise a hook moved to docs/ is listed under its new name only, and nothing runs.
    if [[ -n "${2:-}" ]] && changed="$(git -C "$REPO_ROOT" diff --name-only --no-renames "$2" HEAD 2>/dev/null)" \
        && printf '%s\n' "$changed" | python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import gitea_pr
paths = [line.strip() for line in sys.stdin if line.strip()]
hits = [p for p in paths if p == "scripts/clean-install-gate.sh"
        or any(gitea_pr._match_gate_pattern(p, pat) for pat in gitea_pr.GATE_PATH_PATTERNS)]
print("install, hook or settings files changed:", *hits or ["none"], file=sys.stderr)
sys.exit(10 if not hits else 0)' "$SCRIPT_DIR"; [[ $? -eq 10 ]]; then
        echo "GATE: skipped — no install, hook or settings file changed"
        exit 0
    fi
    work=/gate
    mkdir "$work" || { echo "GATE: blocked — /gate exists, so this container isn't fresh"; exit 2; }
else
    command -v docker >/dev/null && docker info >/dev/null 2>&1 \
        || { echo "GATE: blocked — docker unavailable"; exit 2; }
    work="$(mktemp -d)"
    trap 'rm -rf "$work"' EXIT
fi
if [[ "${1:-}" == "--worktree" ]]; then
    (cd "$REPO_ROOT" && git ls-files -co --exclude-standard -z \
        | xargs -0 tar -cf "$work/src.tar" --) \
        || { echo "GATE: blocked — could not pack the worktree"; exit 2; }
else
    # Take the old pass away first: a run that is killed must not leave one behind.
    rm -f "$REPORT"
    head_sha="$(git -C "$REPO_ROOT" rev-parse HEAD)" \
        || { echo "GATE: blocked — no HEAD commit"; exit 2; }
    git -C "$REPO_ROOT" archive --format=tar -o "$work/src.tar" "$head_sha" \
        || { echo "GATE: blocked — git archive HEAD failed"; exit 2; }
fi
cp "$0" "$work/gate.sh"
mkdir -p "$CACHE/uv" "$(dirname "$LOG")"

if [[ $here == 1 ]]; then
    echo "clean-install gate: this container, log $LOG" >&2
    mkdir -p /root/.cache/uv
    HOME=/root bash "$work/gate.sh" --inside >"$LOG" 2>&1
    drc=$?
    tail -n 60 "$LOG" >&2    # the container and its log are gone after the job
else
    echo "clean-install gate: $IMAGE, log $LOG" >&2
    docker run --rm -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
        -e GATE_SHIM_PLUGIN_FAIL="${GATE_SHIM_PLUGIN_FAIL:-0}" \
        -v "$work:/gate" -v "$CACHE/uv:/root/.cache/uv" "$IMAGE" \
        bash /gate/gate.sh --inside >"$LOG" 2>&1
    drc=$?
fi

if [[ ! -f "$work/result" ]]; then
    echo "GATE: fail — container exited $drc before install.sh finished (see $LOG)"
    exit 1
fi
# install.sh finished, but the checks after it may not have: a killed container must not count as "nothing failed".
if [[ $drc -ne 0 || ! -f "$work/fails" ]]; then
    echo "GATE: fail — container exited $drc before the checks finished (see $LOG)"
    exit 1
fi
# shellcheck disable=SC1091
source "$work/result"
mapfile -t fails < <(grep -v '^$' "$work/fails" 2>/dev/null)
cp "$work/claude-calls.log" "$REPO_ROOT/state/clean-install-gate-claude-calls.log" 2>/dev/null
if [[ ${#fails[@]} -eq 0 ]]; then
    if [[ -n "${head_sha:-}" && "${GATE_SHIM_PLUGIN_FAIL:-0}" != 1 ]]; then
        printf '{"state": "pass", "git_head": "%s"}\n' "$head_sha" >"$REPORT"
    fi
    echo "GATE: pass (${INSTALL_SECONDS} s; target 900 s)"
    exit 0
fi
printf '    - %s\n' "${fails[@]}" >&2
echo "GATE: fail — ${#fails[@]} check(s) (install ${INSTALL_SECONDS} s; see $LOG)"
exit 1
