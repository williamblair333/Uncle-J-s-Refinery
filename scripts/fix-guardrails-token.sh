#!/usr/bin/env bash
# Teach upstream claude-guardrails' secret list what a Gitea token looks like.
#
# A Gitea token is 40 hex characters with no prefix, so it looks like a git commit hash and upstream's list has no
# entry for it. A live one was pasted in chat on 2026-10-19, and until 2027-01-01 the prompt scanner would have let
# it through again, also as GITEA_TOKEN=... . This adds one entry to patterns/secrets.json, which scan-secrets.sh
# (prompts) and scan-commit.sh (staged lines) share: 40 hex right after a word like token, password or secret, or a
# prompt that is nothing but 40 hex. A hash in ordinary text stays allowed.
# install-guardrails.sh re-copies upstream's list, so it calls this afterwards. Idempotent; atomic write, .bak backup.
#
# Usage: fix-guardrails-token.sh [--check] [path-to-secrets.json]
set -euo pipefail
MODE="fix"
if [[ "${1:-}" == "--check" ]]; then MODE="check"; shift; fi
LIST="${1:-${HOME}/.claude/hooks/patterns/secrets.json}"
NAME="Gitea token (40 hex after a word like token, or alone)"
REGEX="(?i)(?<![a-z])(?:[a-z0-9]+_)*(?:token|password|passwd|secret)s?(?:\\s+(?:is|was))?[\"'\`]?\\s*[:=\\s]\\s*[\"'\`]?[0-9a-f]{40}(?![0-9a-f])|\\A\\s*[0-9a-f]{40}\\s*\\z"

if [[ ! -f "$LIST" ]]; then
  echo "    OK  no secret list at $LIST — nothing to add to"
  exit 0
fi
if ! jq -e 'type == "array" and all(.[]; has("n") and has("r"))' "$LIST" >/dev/null 2>&1; then
  echo "    X   $LIST isn't the list of {n, r} entries this knows — left as it is" >&2
  exit 1
fi
if jq -e --arg n "$NAME" --arg r "$REGEX" 'any(.[]; .n == $n and .r == $r)' "$LIST" >/dev/null; then
  echo "    OK  the secret list knows Gitea tokens"
  exit 0
fi
if [[ "$MODE" == "check" ]]; then
  echo "    X   the secret list doesn't know Gitea tokens — run scripts/fix-guardrails-token.sh"
  exit 1
fi

tmp="$(mktemp "$(dirname "$LIST")/.secrets.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
jq --arg n "$NAME" --arg r "$REGEX" 'map(select(.n != $n)) + [{n: $n, r: $r}]' "$LIST" > "$tmp"
chmod --reference="$LIST" "$tmp"
cp -p "$LIST" "$LIST.bak"
mv "$tmp" "$LIST"
echo "    OK  the secret list now knows Gitea tokens ($LIST)"
