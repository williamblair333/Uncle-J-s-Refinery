- QF 3.2-b: the memory export drops any session whose cwd is under a root in
  `config/memweave-local-only-roots.txt` (anatomy-lab, patentengine, business, and their worktrees), or whose
  tool calls named a path under one. It refuses to run if that file is missing. A test keeps every root also
  listed in `config/delegate-local-only.txt`. The tool-input trigger stays because invention-guard covers only
  `inventions/`, not `figures/<n>` marked `invention: yes` (manager: a MUST before the first invention figure,
  on the 3.5 build list). Effect: sessions that touched those paths (QF workers, the manager) leave memory;
  over-excluding is the safe direction. Not checked on real transcripts (the dry run was denied); unit tests
  only. Tests override paths with `MEMWEAVE_LOCAL_ONLY_FILE` and `WORKTREES`.
- Codex wrote the core before hitting its usage limit; agy switched it to the dedicated roots file and added the
  subset test; Claude reviewed it. Codex reviews the final diff after 16:52.
