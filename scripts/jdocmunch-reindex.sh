#!/usr/bin/env bash
# Drift-gated jdocmunch index refresh. Safe to run on cron or by hand.
#
# Unlike the jcodemunch equivalent, jdocmunch indexes MANY source roots (9 at time
# of writing), most of them outside this repo. So this script does not take a single
# path: it enumerates the manifests already present in ~/.doc-index/local/ and
# refreshes only the ones whose source has actually moved.
#
# Drift detection, per repo:
#   * git source root      -> current HEAD vs the manifest's recorded head_sha
#   * non-git source root  -> newest file mtime in the tree vs manifest indexed_at
#   * either               -> config/docs-index-ignore.txt vs the patterns the index was built with
#   * either, and fastembed is installed -> an index mostly without embeddings is rebuilt: an
#     ordinary update embeds only changed files, so an older index would stay word-only
#
# A repo whose source root has vanished is skipped, not fatal — one relocated
# project must not stop the other eight from refreshing.
#
# Exit codes: 0 = all good (including "nothing drifted"), 1 = at least one repo
# failed to reindex, 2 = manifest schema is not the version we know how to read.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_ROOT="${QF_JDOCMUNCH_REINDEX_ROOT:-$(cd "$SCRIPT_DIR/.." && pwd)}"
if grep -qxF "uncle-j-jdocmunch-reindex" "$PROJ_ROOT/state/disabled-features" 2>/dev/null; then
    printf 'switched off by state/disabled-features (%s)\n' "uncle-j-jdocmunch-reindex"
    exit 0
fi
JDOCMUNCH="$PROJ_ROOT/.venv/bin/jdocmunch-mcp"
PY="$PROJ_ROOT/.venv/bin/python"
IDX="$HOME/.doc-index/local"
LOG="$PROJ_ROOT/state/jdocmunch-reindex.log"

# The manifest schema this script knows how to read. If jdocmunch ships a new
# index_version, field names may have moved — and reading a renamed field yields
# empty-vs-empty, which silently looks like "nothing drifted". Fail loud instead.
EXPECTED_INDEX_VERSION=3

# ── Local-only repos ──────────────────────────────────────────────────────────
#
# Repos here are indexed with NO summarizer calls and NO embedding calls, so
# nothing in their corpus can leave the machine. index_local defaults to
# use_ai_summaries=True and use_embeddings="auto"; both would reach for whatever
# provider the environment happens to expose, silently, with no log line.
#
# jaredrhod-brain is the Obsidian vault at /opt/proj/jaredrhod/vaults/brain. It
# holds a personal-context note that was deliberately kept out of boot context
# precisely so it is not transmitted to a model provider, plus a frozen archive
# of migrated memory. Summarizing it would defeat both.
#
# Deliberately an allowlist, not a global default: the other nine doc repos are
# ordinary project documentation and keep whatever behaviour they had.
#
# Repos also get corpus exclusions via LOCAL_ONLY_IGNORE below.
#
# KEYED BY SOURCE ROOT, NOT BY REPO NAME (changed 2026-08-19)
#
# jdocmunch lets any number of indexes point at one source tree, each under its
# own <name>.json manifest. The allowlist used to hold repo NAMES, so a second
# index of the same tree under a different name was classified "default" and got
# summaries, embeddings, and the full corpus — the exact posture this list
# exists to prevent, reachable by typing a different --name.
#
# That is not hypothetical: `bill-brain-vault` sat beside `jaredrhod-brain` over
# /opt/proj/jaredrhod/vaults/brain for a day, and its raw mirror under
# ~/.doc-index/local/ held both credential-bearing files the exclusion below
# drops. Keying on the resolved source root makes the bypass unreachable — the
# posture follows the tree, which is where the risk actually lives.
LOCAL_ONLY_ROOTS=(
    /opt/proj/jaredrhod/vaults/brain
)

# Extra gitignore-style patterns, keyed by source root. Files matched here never
# enter the corpus OR the cached raw mirror under ~/.doc-index. Since the
# prune-compensation shim was removed (2026-08-16), these are the ONLY patterns
# this script passes — so they are load-bearing, not supplementary.
#
# Two campaign-forge entries in the vault's frozen migrated-memory snapshot hold
# the same credential in clear text. Indexing copies file bytes into the raw
# mirror, which would put that secret in a second location outside the vault's
# own repo — and the vault is deliberately remote-less. Keep them out entirely.
#
# Counted by inspection on 2026-08-15, not from the vault's own note, which
# listed only the networking file. If you add files to that snapshot, re-check.
declare -A LOCAL_ONLY_IGNORE=(
    [/opt/proj/jaredrhod/vaults/brain]="12 - Archive/Migrated Memory 2026-08-15/-opt-proj-campaign-forge/project_foundry_networking.md
12 - Archive/Migrated Memory 2026-08-15/-opt-proj-campaign-forge/project_foundry_gm_password.md"
)

# Resolve a source root to one canonical spelling before comparing. A manifest
# records whatever path it was indexed with, so a symlinked or trailing-slash
# variant of the same tree would miss a literal string compare — and missing
# means "default posture", which is the failure this test exists to stop.
# Falls back to the trailing-slash-stripped literal when the path is gone, so a
# vanished root still compares equal to its allowlist entry rather than
# silently downgrading to default.
canonical_root() {
    local p=${1%/}
    if [[ -d "$p" ]]; then (cd "$p" && pwd -P); else printf '%s' "$p"; fi
}

# Membership test for the allowlist above. Takes a SOURCE ROOT, not a repo name.
is_local_only() {
    local candidate entry
    candidate="$(canonical_root "$1")"
    # The +"..." form keeps `set -u` from aborting the whole run if the allowlist
    # is ever emptied — an empty allowlist means "nothing is forced", not "crash".
    for entry in ${LOCAL_ONLY_ROOTS[@]+"${LOCAL_ONLY_ROOTS[@]}"}; do
        [[ "$(canonical_root "$entry")" == "$candidate" ]] && return 0
    done
    return 1
}

mkdir -p "$PROJ_ROOT/state"
log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG"; }

# Prevent concurrent runs (cron + manual invocation can overlap).
# exec failure (disk full, /tmp not writable) is an error — log and bail rather
# than silently masquerading as a concurrency skip.
# mkdir is atomic everywhere and needs no flock, which MSYS/Git Bash does not ship.
# See scripts/jcodemunch-reindex.sh for why the flock form failed open on Windows.
LOCK="${TMPDIR:-/tmp}/uncle-j-jdocmunch-reindex.lock.d"
# See scripts/jcodemunch-reindex.sh: a killed run leaves the dir behind and the
# EXIT trap never fires, silently skipping every later run.
if [[ -d "$LOCK" ]] && [[ -n "$(find "$LOCK" -maxdepth 0 -mmin +120 2>/dev/null)" ]]; then
    log "Stale lock (>2h) — reclaiming $LOCK"
    rmdir "$LOCK" 2>/dev/null || true
fi
if ! mkdir "$LOCK" 2>/dev/null; then
    if [[ -d "$LOCK" ]]; then
        log "Reindex already running — skipping."
        exit 0
    fi
    log "ERROR: cannot create lock dir $LOCK (disk full or TMPDIR not writable)"
    exit 1
fi
started="$(mktemp "${TMPDIR:-/tmp}/jdoc-rebuild-start.XXXXXX")"
trap 'rm -f -- "$started"; rmdir "$LOCK" 2>/dev/null || true' EXIT

if [[ ! -x "$JDOCMUNCH" ]]; then
    log "ERROR: jdocmunch-mcp not found at $JDOCMUNCH"
    exit 1
fi
if [[ ! -d "$IDX" ]]; then
    log "ERROR: doc index not found at $IDX — nothing to refresh"
    exit 1
fi

# Emit one TAB-separated decision line per indexed repo:
#   REINDEX <name> <source_root> <reason>
#   SKIP    <name> <source_root> <reason>
#   SCHEMA  <name> <source_root> <reason>
#   WARN    <name> <source_root> <reason>   (extra line, beside the repo's own decision)
#   REBUILD <name> <source_root> <reason>   (as REINDEX, but from scratch, to embed every section)
# Decision logic lives here (rather than in bash) so the JSON parsing and the
# mtime walk stay readable.
plan() {
    local can_embed=0
    "$PY" -c 'import importlib.util, sys; sys.exit(importlib.util.find_spec("fastembed") is None)' && can_embed=1
    "$PY" - "$IDX" "$EXPECTED_INDEX_VERSION" "$can_embed" ${LOCAL_ONLY_ROOTS[@]+"${LOCAL_ONLY_ROOTS[@]}"} <<'PY_EOF'
import datetime, json, os, pathlib, re, subprocess, sys

idx = pathlib.Path(sys.argv[1])
expected_version = int(sys.argv[2])
can_embed = sys.argv[3:4] == ["1"]
# These keep --embeddings off, so they would look word-only every night.
local_only = {os.path.realpath(root) for root in sys.argv[4:]}

# Sidecar files share the <name>.*.json shape; only <name>.json is the manifest.
# .summary.json is written by index_local itself alongside the manifest (same
# indexed_at) since the 2026-08 jdocmunch — treating it as a repo named
# "<name>.summary" makes index_local fail with KeyError 'owner'.
SIDECARS = (".related.json", ".terms.json", ".boilerplate.json", ".duplicates.json",
            ".summary.json")


def emit(verdict, name, root, reason):
    # bash's read takes two tabs in a row as one, so an empty root would swallow the reason.
    print(f"{verdict}\t{name}\t{root or '-'}\t{reason}")


# realpath(source_root) -> [manifest names]. Populated as manifests are read;
# drained into DUP lines after the loop so the report is complete before the
# duplicate verdict is emitted.
roots_seen = {}


def exclusions_changed(root, data):
    """True when the repo's own exclusion list isn't the one its index was built with.

    The watcher brings an index to HEAD without reading that list, so HEAD alone would
    keep a changed list from ever being applied.
    """
    try:
        with open(os.path.join(root, "config", "docs-index-ignore.txt"), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return False
    wanted = {line for line in lines if line and not line.startswith("#")}
    # The indexer keeps its stored patterns when it is given none, so an empty list changes nothing.
    return bool(wanted) and wanted != set(data.get("corpus_shape_patterns") or [])


HASH = re.compile(r'"hash"\s*:\s*"([^"#]+)')


def word_only(name, data):
    """True when fewer than half of the index's different sections have an embedding."""
    wanted = {s.get("content_hash") for s in data.get("sections") or []} - {None, ""}
    have, lines = set(), 0
    try:
        with open(idx / f"{name}.embeddings.jsonl", encoding="utf-8") as fh:
            for line in fh:  # {"hash": "<content hash>#<version>", "vector": [...]}, after one header line
                lines += 1
                if found := HASH.search(line):
                    have.add(found[1])
    except OSError:
        pass
    if lines > 1 and not have:
        # A rebuild would write the same unreadable file, tonight and every night after.
        emit("WARN", name, "", "can't read its embeddings file, so not rebuilt: did jdocmunch change the format?")
        return False
    return len(wanted & have) * 2 < len(wanted)


def newest_mtime(root):
    """Newest mtime under root, skipping VCS and dependency noise."""
    newest = 0.0
    skip = {".git", "node_modules", "__pycache__", ".venv", ".mypy_cache", ".pytest_cache"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for fn in filenames:
            try:
                m = os.stat(os.path.join(dirpath, fn)).st_mtime
            except OSError:
                continue
            if m > newest:
                newest = m
    return newest


for manifest in sorted(idx.glob("*.json")):
    if any(manifest.name.endswith(s) for s in SIDECARS):
        continue
    name = manifest.name[: -len(".json")]
    try:
        with manifest.open() as fh:
            data = json.load(fh)
    except Exception as exc:
        # An unparseable manifest is exactly the torn-write case; rebuilding is
        # the correct repair, but we have no source_root to rebuild from.
        emit("SKIP", name, "", f"manifest unreadable ({type(exc).__name__}) — run index-local by hand")
        continue

    version = data.get("index_version")
    if version != expected_version:
        emit("SCHEMA", name, "", f"index_version={version!r}, expected {expected_version}")
        continue

    root = data.get("source_root") or ""
    if not root:
        emit("SKIP", name, "", "manifest has no source_root")
        continue
    if not os.path.isdir(root):
        emit("SKIP", name, root, "source root no longer exists")
        continue

    # Two manifests over one tree is how a local-only posture got bypassed on
    # 2026-08-19: the second index carried a different name, so the name-keyed
    # allowlist did not recognise it. The classification is now root-keyed and
    # cannot miss — but a duplicate is still worth saying out loud, because the
    # doc WATCHER refreshes manifests directly and never consults this script.
    # Nothing here deletes one; that is a human call.
    roots_seen.setdefault(os.path.realpath(root), []).append(name)

    if exclusions_changed(root, data):
        emit("REINDEX", name, root, "config/docs-index-ignore.txt changed")
        continue

    if can_embed and os.path.realpath(root) not in local_only and word_only(name, data):
        emit("REBUILD", name, root, "word-only index, and fastembed is installed")
        continue

    # git root -> compare HEAD against the recorded sha
    git_dir = os.path.join(root, ".git")
    if os.path.exists(git_dir):
        try:
            head = subprocess.run(
                ["git", "-C", root, "rev-parse", "HEAD"],
                capture_output=True, text=True, timeout=30,
            ).stdout.strip()
        except Exception:
            head = ""
        recorded = (data.get("head_sha") or "").strip()
        if head and recorded and head == recorded:
            emit("SKIP", name, root, f"at HEAD {head[:8]}")
        elif head:
            emit("REINDEX", name, root, f"HEAD {head[:8]} != indexed {recorded[:8] or 'none'}")
        else:
            emit("REINDEX", name, root, "cannot read git HEAD — refreshing to be safe")
        continue

    # non-git root -> compare newest file mtime against indexed_at
    indexed_at = data.get("indexed_at") or ""
    try:
        stamp = datetime.datetime.fromisoformat(indexed_at).timestamp()
    except Exception:
        emit("REINDEX", name, root, "indexed_at unreadable — refreshing to be safe")
        continue
    newest = newest_mtime(root)
    if newest > stamp:
        when = datetime.datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M")
        emit("REINDEX", name, root, f"file modified {when} after index {indexed_at[:16]}")
    else:
        emit("SKIP", name, root, f"no changes since {indexed_at[:16]}")

for shared_root, names in sorted(roots_seen.items()):
    if len(names) > 1:
        emit("DUP", ",".join(sorted(names)), shared_root,
             f"{len(names)} manifests share this source root")
PY_EOF
}

# jdocmunch keeps its own <name>.json.lock. If a serve process or another indexer
# holds it, rewriting the manifest underneath risks a torn read — skip this pass.
#
# The probe runs in Python, not flock. MSYS/Git Bash ships no flock (see the LOCK
# block above), and the old `flock -n 8 8>>"$lockfile"` form failed CLOSED here:
# `command not found` is non-zero, so the guard took its "held" branch for every
# repo whose lockfile merely EXISTS. jdocmunch's writer opens that file with
# O_CREAT on every index write and never removes it, so once a repo had been
# indexed once the file was permanent — and this guard then skipped that repo on
# every run, forever, while the script still logged Done and exited 0.
#
# The probe deliberately mirrors the writer it guards, jdocmunch_mcp's
# storage/doc_store.py::_index_write_lock: fcntl.flock on POSIX, and on Windows
# msvcrt.locking of one byte at offset 0. Matching the primitive AND the offset
# is what makes the answer meaningful — a Windows byte-range lock is mandatory,
# so a lock held at byte 0 cannot probe as free. Hence the explicit seek(0).
#
# When neither primitive is importable the probe fails OPEN and says so: a guard
# that cannot evaluate must not silently disable the job it guards. Runs racing
# ourselves are already covered by the mkdir lock above.
#
# Probe exit codes: 0 = held, 1 = free, 2 = cannot determine.
repo_locked() {
    local lockfile="$IDX/$1.json.lock"
    [[ -f "$lockfile" ]] || return 1

    "$PY" - "$lockfile" 2>>"$LOG" <<'PY_EOF'
import os, sys

try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

if fcntl is None and msvcrt is None:
    sys.exit(2)

try:
    fd = os.open(sys.argv[1], os.O_RDWR)
except OSError:
    sys.exit(2)

try:
    os.lseek(fd, 0, os.SEEK_SET)
    if fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit(0)
        fcntl.flock(fd, fcntl.LOCK_UN)
    else:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            sys.exit(0)
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    sys.exit(1)
finally:
    os.close(fd)
PY_EOF

    local rc=$?
    case "$rc" in
        0) return 0 ;;
        1) return 1 ;;
        *) log "WARN    $1 — lock probe unusable (rc=$rc); proceeding without the guard"
           return 1 ;;
    esac
}

# Run one repo's index refresh: run_index_local ROOT NAME. It lives in a lib so the
# tests can drive it with a stub CLI; the header there says why it is the CLI now.
# shellcheck source=lib/jdocmunch-index-local.sh
source "$SCRIPT_DIR/lib/jdocmunch-index-local.sh"

log "Scanning $IDX for drifted doc indexes ..."

PLAN="$(plan)"
if [[ -z "$PLAN" ]]; then
    log "ERROR: no manifests found in $IDX"
    exit 1
fi

schema_error=0
failed=0
reindexed=0
skipped=0
# Counted separately from `reindexed` so the summary can tell "nothing drifted"
# apart from "everything drifted and every one was skipped" — see the closing
# WARN below.
drifted=0
# Manifests sharing one source root. Reported, never acted on — see the DUP case.
duplicates=0
# Set when a rebuild left an index without embeddings (no model, no network): the
# rest of this run then does ordinary updates, and the next run tries again.
embed_failed=0

while IFS=$'\t' read -r verdict name root reason; do
    [[ -z "$verdict" ]] && continue
    case "$verdict" in
        SCHEMA)
            log "SCHEMA  $name — $reason"
            schema_error=1
            ;;
        WARN)
            log "WARN    $name — $reason"
            ;;
        SKIP)
            log "skip    $name — $reason"
            skipped=$((skipped + 1))
            ;;
        DUP)
            # Not an error and not an exit-code failure: a second index over one
            # tree is legitimate (a scratch copy, a rename mid-flight). It is
            # reported because the watcher indexes each manifest on its own
            # stored posture, so a duplicate created by hand inherits nothing
            # from LOCAL_ONLY_ROOTS until this script next touches it.
            log "WARN    duplicate source root $root — manifests: $name ($reason)"
            duplicates=$((duplicates + 1))
            ;;
        REINDEX|REBUILD)
            drifted=$((drifted + 1))
            rebuild=""
            [[ "$verdict" == REBUILD && "$embed_failed" -eq 0 ]] && rebuild=rebuild
            if repo_locked "$name"; then
                log "skip    $name — index lock held by another process"
                skipped=$((skipped + 1))
                continue
            fi
            log "${rebuild:-reindex} $name — $reason"
            touch "$started"
            if run_index_local "$root" "$name" $rebuild; then
                reindexed=$((reindexed + 1))
                # Without a model the old file, if there is one, is left as it was.
                if [[ -n "$rebuild" && ! "$IDX/$name.embeddings.jsonl" -nt "$started" ]]; then
                    embed_failed=1
                    log "WARN    $name — rebuilt, but without embeddings; no more rebuilds in this run"
                fi
            else
                log "ERROR   $name — index-local failed (see above)"
                failed=$((failed + 1))
            fi
            ;;
    esac
done <<<"$PLAN"

log "Done. drifted=$drifted reindexed=$reindexed skipped=$skipped failed=$failed duplicates=$duplicates"

# "reindexed=0 failed=0" is the same shape whether nothing needed doing or the
# guard rejected everything that did — and that ambiguity is exactly what let a
# permanently-stuck lock guard read as healthy for the life of the Windows port.
# Name the difference out loud. Not an exit-code failure: a serve process holding
# the lock during an interactive session is legitimate and would otherwise alarm
# every night.
if [[ "$drifted" -gt 0 && "$reindexed" -eq 0 && "$failed" -eq 0 ]]; then
    log "WARN: ${drifted} repo(s) drifted but none were reindexed — all skipped by the lock guard."
    log "WARN: if this repeats nightly the index is silently frozen; check for a stuck lock in $IDX"
fi

if [[ "$schema_error" -eq 1 ]]; then
    log "ERROR: manifest schema changed — this script needs updating for the new index_version."
    exit 2
fi
[[ "$failed" -gt 0 ]] && exit 1
exit 0
