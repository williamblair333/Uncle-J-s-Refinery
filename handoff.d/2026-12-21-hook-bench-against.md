## 2026-12-21 — Hook replay before merging guard changes

Run `just hook-bench --hook NAME --against HEAD --max-events 3000` before committing a guard change. Use the merge base as REF for committed changes. The comparison requires one installed repository link and uses saved events with the installed hook when given `--from`.

Exit 3 flags differences and exit 1 flags new errors. Check the missing cwd count because these events run from the checkout with the original cwd in the payload.
