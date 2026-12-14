---
name: verify-handoff-claims
description: Before repeating any "outstanding" or "not yet done" item from a handoff doc, cross-check it against the actual source. Prevents propagating stale claims that were already resolved upstream. Inside prior-art-check, verify memweave hits with action-pending language such as awaiting, needs, consider, TODO, blocked, in progress, will be, or outstanding.
---

## When to Use

Invoke before reporting open work from any handoff document (TODO.md, STATUS.md, NOTES.md, session diary, or memweave corpus note) when those docs may lag behind recent commits.

## Key Steps

1. **Read the handoff doc** — identify all items marked open (`[ ]`, "pending", "not yet", priority table entries).

2. **Cross-check against git log** — scan recent commit messages for evidence each item is done:
   ```bash
   git log --oneline -20
   ```

3. **Cross-check against memweave** — search for the last session snapshot:
   - `.venv-memweave/bin/python scripts/memweave/mw_search.py "<topic keywords>" --k 5`
   - Look for "Open items" or "completed this session" sections

4. **Verify against source files** — for any item where git log is ambiguous, check the actual implementation exists (use `search_symbols` or `get_file_outline`, not grep).

5. **Produce a verified state report** — split into two lists:
   - **Stale (already done)**: item + commit SHA + evidence string
   - **Confirmed open**: items with no git/source evidence of completion

6. **Update the docs** — tick the stale checkboxes, fix priority tables, rewrite "What's Next" sections to reflect confirmed-open items only.

## Notes

- Commit message keywords to look for: feature name fragments, module names, UI component names — not just exact TODO text.
- Priority tables in STATUS.md often lag even further than checkbox lists — check them separately.
- memweave corpus notes may also be stale; always prefer git log as ground truth.

## Guard pending claims in memory search results

Apply this inside `prior-art-check`, to the hits its memweave search returns. Scan each hit's body case-insensitively for `pending`, `awaiting`, `needs`, `consider`, `TODO`, `blocked`, `in progress`, `not yet`, `will be` and `outstanding`. Flag claims of remaining action. Skip completed history such as “merged 2026-05-15” and key names that contain “pending” without an open action.

Use the source that owns the current state:
- PR or issue: `gh pr view <number>` or `gh issue view <number>`.
- Package or code: check freshness or run `git log --oneline -5` in the relevant repo.
- Config or infrastructure: read the live file or service status.

Report the checked status. For example, an upstream PR can merge while the memory hit still says “awaiting review.” Healthcheck 9e checks whether we are behind upstream, so compare the tracking claim itself with the live source even after a clean healthcheck. Correct the corresponding note in `~/.uncle-j-memory/memory/` with the verified status and date for nightly `sync_memory.sh` re-embedding, then continue the prior-art check.

(Folded in from stale-pending-memory-guard on 2026-12-06; William approved removing it 12-06, removed 2026-12-14.)
