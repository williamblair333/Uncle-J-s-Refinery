## 2026-12-07 — Claude Code guards fail closed

The reliability installer configures registered blocking guards to deny tool calls when a hook fails to run. Each guard has a shell-level off switch that works even when its interpreter is missing. Session start warns about active switches, and the write guards treat the switch directory as a surface.

Round 2 protects off switches from direct tool access, flags newly modified switches at session start, and adds stricter settings validation, conflict detection, and entry-level undo.

Round 3 records applies before replacing settings, requires opt-in for lower guard coverage, recognizes guards after interpreter flags and env prefixes, and warns about the test switch-directory override.
