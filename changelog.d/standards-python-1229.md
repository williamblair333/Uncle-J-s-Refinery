## 2026-12-29

- **Session start: `STANDARDS.md` is read on machines whose `python3` has no PyYAML.** `standards_check.py` now switches to the stack's own Python, so the start-up line, the "full list" command it prints and `--check` all work there. Before, the line said "PyYAML is not installed" and the open gaps never showed. When no Python has PyYAML, the message names `install.sh` as the fix.
