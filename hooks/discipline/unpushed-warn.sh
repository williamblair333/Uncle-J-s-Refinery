#!/usr/bin/env bash
# Stop hook — warns when current branch has unpushed commits, once per session and commit.
# Non-blocking: outputs systemMessage only; never delays or blocks session exit.
[[ "${UNPUSHED_WARN:-}" == "off" ]] && exit 0  # docs/discipline-hooks.md, "Switch one off"
set -uo pipefail

# Find repo root; exit cleanly if not in a git repo
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0

# Check if upstream tracking branch is set; exit cleanly if not
UPSTREAM=$(git -C "$REPO_ROOT" rev-parse --abbrev-ref --symbolic-full-name @{u} 2>/dev/null) || exit 0

# Count unpushed commits — timeout 5s so hook never blocks session exit
COUNT=$(timeout 5 git -C "$REPO_ROOT" log "@{u}..HEAD" --oneline 2>/dev/null | wc -l | tr -d ' ') || exit 0

[[ "${COUNT:-0}" -gt 0 ]] || exit 0

# Said already in this session for this commit: stay quiet. When the note can't be read or written, warn.
INPUT=""
[[ -t 0 ]] || IFS= read -r -t 2 -d '' INPUT  # two seconds at most, also when stdin is never closed
SESSION=$(jq -r '.session_id // empty' 2>/dev/null <<<"$INPUT")
SEEN=$(git -C "$REPO_ROOT" rev-parse --absolute-git-dir 2>/dev/null)/unpushed-warn
NOW="$SESSION $(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null)"
if [[ -n "$SESSION" ]]; then
    [[ "$(cat "$SEEN" 2>/dev/null)" == "$NOW" ]] && exit 0
    { printf '%s\n' "$NOW" > "$SEEN"; } 2>/dev/null
fi

BRANCH=$(git -C "$REPO_ROOT" branch --show-current 2>/dev/null || echo "unknown")

jq -n --argjson count "$COUNT" --arg branch "$BRANCH" --arg upstream "$UPSTREAM" \
  '{"systemMessage": ("⚠ " + ($count|tostring) + " unpushed commit(s) on " + $branch + " → " + $upstream + "\n  git push")}' || exit 0
