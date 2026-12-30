## 2026-12-29

- **Added:** `pipe-to-shell-guard` has an off-switch file like the other blocking guards (`docs/discipline-hooks.md`, "Switch one off"). It was the last hook that could only be stopped by editing the settings file. If the guard itself fails, the command is now refused.
- **Fixed:** a new machine got upstream's inline pipe-to-shell rule, which also blocks `curl … | sha256sum`, has no off switch, and came back beside our guard after every guardrails install. `install-guardrails.sh` now runs `scripts/repoint-pipe-guard.sh`, which replaces that rule, or drops it where the guard is already wired.
- **Fixed:** `scripts/repoint-pipe-guard.sh` called its own guard mangled once the off switch was in front of it. It also keeps a linked `settings.json` a link, and writes nothing if the file changed meanwhile. A guard wired for `Bash|Edit` or `.*` counts as wired.
