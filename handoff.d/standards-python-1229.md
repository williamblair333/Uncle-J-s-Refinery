## 2026-12-29: STANDARDS.md without a system PyYAML

- `standards_check.py` runs itself again with the stack venv's Python when `python3` has no PyYAML. CI has `python3-yaml` installed and three hook tests skip without it, so the gap never showed there; the new tests use a `python3` without PyYAML.
