#!/usr/bin/env bash
# precommit-scan.sh — git pre-commit gate: block a commit whose STAGED text files
# carry invisible Unicode, or (with --rules) break a project's own pattern rules.
# Report-only: it never rewrites anything.
#
# Scans the staged blobs (what will be committed), not the working tree, by
# copying each one out of the index into a temp dir. Same file selection as
# audit-repo.sh (pathspec.sh).
#
# Options, for use from another project's hook (paths relative to that repo's root):
#   --rules FILE     also run rules_scan.py with FILE (deny/allow/require rules;
#                    format in rules_scan.py). The project's rules stay its own data.
#   --pathspec FILE  a bash file that sets JSCRUB_PATHSPEC=(...), used instead of
#                    pathspec.sh (whose exclusions are this repo's fixtures).
# A named file that is missing blocks the commit: a gate that can't load its
# rules must not pass.
#
# Deliberately NOT wired: `jscrub clean`, `--in-place`, `--follow-symlinks`. A hook
# that rewrites files mid-commit would commit bytes nobody reviewed. On a hit it
# prints the findings and the manual fix, and exits 1.
#
# Exit: 0 clean or nothing to scan, 1 findings or unscannable file (blocks the
# commit). Bypass for a known-intentional fixture: add it to the pathspec file.
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
JSCRUB="$SELF_DIR/jscrub"
RULES=""
PATHSPEC_FILE="$SELF_DIR/pathspec.sh"

abs() { case "$1" in /*) printf '%s' "$1" ;; *) printf '%s' "$REPO_ROOT/$1" ;; esac; }
while [ $# -gt 0 ]; do
    case "$1" in
        --rules)    RULES="$(abs "${2:?--rules needs a file}")"; shift 2 ;;
        --pathspec) PATHSPEC_FILE="$(abs "${2:?--pathspec needs a file}")"; shift 2 ;;
        *) echo "precommit-scan: unknown option $1" >&2; exit 1 ;;
    esac
done
for f in "$PATHSPEC_FILE" ${RULES:+"$RULES"}; do
    [ -f "$f" ] || { echo "precommit-scan: $f not found; commit blocked" >&2; exit 1; }
done
# shellcheck source=pathspec.sh
source "$PATHSPEC_FILE"

cd "$REPO_ROOT"
mapfile -d '' STAGED < <(git diff --cached --name-only --diff-filter=ACMR -z -- "${JSCRUB_PATHSPEC[@]}")
[ "${#STAGED[@]}" -gt 0 ] || exit 0

WORK="$(mktemp -d "${TMPDIR:-/tmp}/jscrub-precommit.XXXXXX")"
cleanup() { find "$WORK" -depth -delete 2>/dev/null || true; }
trap cleanup EXIT

for path in "${STAGED[@]}"; do
    # Symlinks are staged as their target path, not content; skip them, as the
    # audit does by default (no --follow-symlinks).
    mode="$(git ls-files -s -- "$path" | cut -d' ' -f1)"
    [ "$mode" = "120000" ] && continue
    mkdir -p "$WORK/$(dirname -- "$path")"
    git show ":$path" > "$WORK/$path"
done

mapfile -d '' FILES < <(cd "$WORK" && find . -type f -print0)
[ "${#FILES[@]}" -gt 0 ] || exit 0

blocked=0
rc=0
(cd "$WORK" && "$JSCRUB" audit --quiet "${FILES[@]}") || rc=$?
if [ "$rc" -ne 0 ]; then
    blocked=1
    cat >&2 <<MSG

jscrub: staged files carry invisible Unicode (or could not be scanned); commit blocked.
  See what is there:  $SELF_DIR/jscrub inspect <file>
  Fix it by hand:     $SELF_DIR/jscrub clean --dry-run <file>   (review, then clean)
  Intentional fixture? Add it to $PATHSPEC_FILE.
MSG
fi

if [ -n "$RULES" ]; then
    rc=0
    (cd "$WORK" && python3 "$SELF_DIR/rules_scan.py" --rules "$RULES" "${FILES[@]}") || rc=$?
    if [ "$rc" -ne 0 ]; then
        blocked=1
        cat >&2 <<MSG

jscrub: staged files break this project's rules ($RULES), or the rules could not
be loaded; commit blocked. Each hit above is path:line:col: rule. Remove the value,
or add an allow rule for a deliberate fake one.
MSG
    fi
fi
exit "$blocked"
