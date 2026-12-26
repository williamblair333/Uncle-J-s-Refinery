## 2026-12-25

- **Added:** `ask_agy`, and `ask_codex` with edits on, no longer call a job done when a file its brief asks for ("Write your report to `review/x.md`") doesn't exist afterwards. They return `error: missing_output` with the file names and keep the reply. A relative name is looked up in the job's folder, or the current one if none was given. On 2026-11-29 a review came back ok that had written no report. 27 past incidents are still open.
