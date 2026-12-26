## 2026-12-25: a Gemini job must leave the file it was asked for

- `missing_outputs` in `scripts/delegate/brief_lint.py` finds the files, `run_agy` and `run_codex` (edits only) check them after the job. Replayed on 1,171 real briefs: 106 name a file to write. In the 794 whose folder still exists it named 9 files that aren't there now, and all 9 were real outputs, not mentions.
- It only sees that the file is missing. A file that was there before and wasn't changed passes, and so does an empty one. From "write a.py and b.py" it checks the first name only.
- Open sessions keep the old behaviour until they restart.
- Without `cwd`, both functions check the current folder; a test covers that for `run_agy`.
