## 2027-01-01: the post-merge hook reads jdocmunch's answer

- `scripts/post-merge-hook.sh` calls `run_index_local` from `scripts/lib/jdocmunch-index-local.sh`, for every pull. About 3 seconds.
- Live after the pull on every host: the git hook is a link to the script.
