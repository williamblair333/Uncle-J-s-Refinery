## 2026-12-29

- Eight more hooks can be switched off with one setting, such as `STALL_GUARD=off` (the list is in `docs/discipline-hooks.md`). Before, the only way was to remove their entry from the settings file.
- The session-start line about switched-off hooks now also reads the settings of the projects in the same parent folder, and names the project. A project's settings file can switch these hooks off for its own sessions, and nothing showed that before. A settings file it cannot read is named and no longer stops the report, also when it is nested thousands deep.
- `turbovec`, left over from a trial, is uninstalled on the main PC and no longer on the list of allowed extra packages. If `just lock-drift` names it on another machine, run `uv pip uninstall turbovec`.
