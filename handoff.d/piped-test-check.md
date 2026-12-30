## 2026-12-29: the drift audit looks for piped tests

- A finding starts with `piped-test:`. Fix the workflow with `set -o pipefail` or `shell: bash` in that step; there is no baseline to update.
- The YAML is read by the Refinery's `.venv`, because cron's system Python has no PyYAML on dma64. If no Python has it, the audit gives one finding that says so.
- It reads workflow files only. A test piped inside a script, a justfile or a `bash -c "..."` string isn't seen.
- It was tried on 338 local workflow files, not on every governed repo. Read the first nightly run after the merge for `piped-test:` lines.
