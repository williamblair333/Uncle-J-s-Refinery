## 2026-12-12 — q68: commit_doc_guard fail-closed

- Deny on error only for git-commit commands (a guard bug must not block every Bash call); override
  `COMMIT_DOC_GUARD_FAIL_OPEN=1`. Bench: 300 real commit commands from the last 150 transcripts give the same
  decision before and after (all allowed). Red check: error path forced open -> 2 deny tests fail.
