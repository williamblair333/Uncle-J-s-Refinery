## 2026-12-29: repairing a broken docs index

- `index-local --rebuild` repairs an index with no sections, but fails on an index file that was cut short; that file has to be moved away first. `healthcheck.sh` prints the right command for each. This replaces the note in `worker-doc-index-1229.md` that a worker with only other repos indexed still fails.
- The index check counts sections inside its error handling, so JSON of another shape is "unreadable", not a crash (found by agy's review).
