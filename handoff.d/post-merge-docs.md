## 2027-01-01: the post-merge hook reads jdocmunch's answer

- `scripts/post-merge-hook.sh` calls `run_index_local` from `scripts/lib/jdocmunch-index-local.sh`, for every pull. 11 to 28 seconds when documents changed, as before; 1 second when none did.
- Live after the pull on every host: the git hook is a link to the script.
