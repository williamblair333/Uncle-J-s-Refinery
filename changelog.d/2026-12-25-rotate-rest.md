## 2026-12-25: every state log has a size limit or a reason not to

- **Fixed:** ten logs and eight jsonl feeds had no rotation rule and could grow without end. They have one now.
- **Added:** the coverage test also checks `.log` files and names built with pathlib, so a new log without a rule fails in CI.
