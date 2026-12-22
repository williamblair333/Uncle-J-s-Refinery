#!/usr/bin/env bash
# Update a checkout's origin/<branch> from the local Gitea without a login. Read-only: it runs git-upload-pack
# inside the Gitea container and never moves a local branch or touches the working tree.
#
#   private_fetch.sh [DIR] [BRANCH]    DIR defaults to the current directory, BRANCH to the origin's default (main)
#
# Settings: PRIVATE_FETCH_CONTAINER (gitea), PRIVATE_FETCH_ROOT (/data/git/repositories), PRIVATE_FETCH_USER (git)
set -euo pipefail

case "${1:-}" in -h|--help) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; esac

die() { echo "private-fetch: $*" >&2; exit 1; }

dir=${1:-.}
container=${PRIVATE_FETCH_CONTAINER:-gitea}
root=${PRIVATE_FETCH_ROOT:-/data/git/repositories}
user=${PRIVATE_FETCH_USER:-git}

git -C "$dir" rev-parse --git-dir >/dev/null 2>&1 || die "$dir is not a git checkout"
url=$(git -C "$dir" config --get remote.origin.url) || die "$dir has no origin remote"
# owner/repo are the last two parts of the URL. Gitea stores both in lower case.
path=${url%/}; path=${path%.git}
repo=${path##*/}; owner=${path%/*}; owner=${owner##*[/:]}
slug=$(printf '%s/%s' "$owner" "$repo" | tr '[:upper:]' '[:lower:]')
# git's ext transport splits on spaces and expands %, so nothing but plain names may reach it.
[[ $slug =~ ^[a-z0-9_][a-z0-9._-]*/[a-z0-9_][a-z0-9._-]*$ ]] || die "can't read owner/repo from the origin URL"
for setting in "$container" "$root" "$user"; do
  [[ $setting =~ ^[A-Za-z0-9_/][A-Za-z0-9._/-]*$ ]] || die "unusable setting: $setting"
done

branch=${2:-$(git -C "$dir" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null | sed 's|^origin/||' || true)}
branch=${branch:-main}
git check-ref-format "refs/heads/$branch" || die "not a branch name: $branch"

ref=refs/remotes/origin/$branch
before=$(git -C "$dir" rev-parse --quiet --verify --short=12 "$ref" || echo none)
git -C "$dir" -c protocol.ext.allow=user fetch --quiet --no-tags --no-write-fetch-head \
  "ext::docker exec -i -u $user $container git-upload-pack $root/$slug.git" "+refs/heads/$branch:$ref" \
  || die "fetch of $slug $branch failed (container '$container' on this machine, repositories under $root)"
after=$(git -C "$dir" rev-parse --short=12 "$ref")
echo "$slug origin/$branch: $before -> $after"

current=$(git -C "$dir" symbolic-ref --quiet --short HEAD || echo "a detached HEAD")
behind=$(git -C "$dir" rev-list --count "HEAD..$ref")
if [ "$behind" -gt 0 ]; then
  echo "NOT updated: the checkout is on $current, $behind commit(s) behind. To move it: git -C '$dir' merge --ff-only origin/$branch"
fi
