## 2026-12-10 — Claude Code invention guard

`install.sh` links the guard into Claude's hooks directory and registers it as a `PreToolUse` hook with matcher `*`. The guard reads `config/invention-roots.txt` relative to the source script. Glob patterns match one path component at a time. `INVENTION_ROOTS_FILE` can override the file for testing.

- **R1** blocks calls whose working directory resolves inside a protected root.
- **R2** blocks checked paths inside a root, including paths through symlinks and relative traversal.
- **R3** blocks anatomy-lab invention path strings, including globs and unusual quoting.
- **R4** blocks an exact `inventions` path component from an anatomy-lab checkout.
- **R5** blocks recursive reads from a protected checkout or any ancestor through Grep, Glob, supported shell commands and MCP indexing and search tools. Sibling directories such as `figures` remain accessible.

File tools check `file_path` and `notebook_path`. Grep checks `path` and `glob`. Glob checks `path` and `pattern`. Bash checks command tokens, including pieces split on assignment and option delimiters. MCP tools check nested string values and skip subtrees under `message`, `prompt`, `content`, `new_string`, `old_string`, `query`, `task`, `body`, `description`, `question`, `text`, `summary`, `note` and `title`. Other tools are subject to the working-directory rule. Malformed calls are denied. If the roots file is unreadable, only checked strings containing `anatomy-lab` cause a denial.

The guard inspects tool-call inputs. Dynamic shell behavior such as `eval`, base64 decoding, or paths computed during execution can evade these checks. Processes outside Claude are beyond the hook's scope.

To disable the guard, create `~/.config/uj-guards/disabled` if needed and run `touch ~/.config/uj-guards/disabled/invention-guard`. For a settings-level undo, remove the invention guard's entry from `hooks.PreToolUse` in `~/.claude/settings.json`.

Run `python3 scripts/invention_guard_bench.py --days 7` to replay recent Claude Code transcripts and report denials and subprocess timings.
- Worker review: an internal error in decide() now denies (it used to escape and exit 1, which Claude Code treats as allow); test_internal_error_denies_instead_of_failing_open. Real 7-day replay: 15,341 calls, 8 denies (all R5: 7 find from /opt/proj without an inventions exclusion, 1 jcodemunch index_folder of anatomy-lab), all intended; R1-R4 0; subprocess p95 31.9 ms.
- Runbook: docs/RUNBOOKS.md "Invention guard" (get inputs, install, configure, verify, undo).
- CI fix: runbook Verify line reworded (test_doc_claims flagged the bare `inventions/` path).
