- QF 3.2-b: the memory export drops any session whose cwd is under a root in
  `config/memweave-local-only-roots.txt` (anatomy-lab, patentengine, business, and their worktrees), or whose
  tool calls named a path under one. It refuses to run if that file is missing. A test keeps every root also
  listed in `config/delegate-local-only.txt`. The tool-input trigger stays because invention-guard covers only
  `inventions/`, not `figures/<n>` marked `invention: yes` (manager: a MUST before the first invention figure,
  on the 3.5 build list). Effect: sessions that touched those paths (QF workers, the manager) leave memory;
  over-excluding is the safe direction. Not checked on real transcripts (the dry run was denied); unit tests
  only. Tests override paths with `MEMWEAVE_LOCAL_ONLY_FILE` and `WORKTREES`.
- Old exports: `sync_memory.sh --all` (the 02:30 cron passes no limit) re-scans every transcript, so the first
  nightly run unlinks every older local-only export too. No separate purge is needed.
- The index follows: memweave's `index()` prunes files no longer on disk (installed memweave `store.py:729-735`
  deletes their chunks, FTS rows and file row; on by default). Their embeddings stay in `chunks_vec`, but vector
  search joins `chunks` (`search/vector.py:141-142`), so they can't be returned.
- Residual: a relative path in a one-off subshell (`cd /opt/proj && cat anatomy-lab/x`) evades the tool-input
  trigger. The per-entry `cwd` catches a persistent `cd` in the main session, but not a subshell.
- Codex wrote the core before hitting its usage limit; agy switched it to the dedicated roots file and added the
  subset test; Claude reviewed it. Codex reviews the final diff after 16:52.

- 16:5x Codex review (2 high, fixed by Codex, manager-reviewed): config entries that are regular files are skipped, all others are roots; tool-input boundary is "not followed by a path-name char".
