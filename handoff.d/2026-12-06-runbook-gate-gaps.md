## 2026-12-06 — runbook gate gaps closed (q66)

- The Runbook that satisfies the gate must name each new command, even in a doc the PR changed. Existing files that gain an `ExecStart=`, `OnCalendar=`, main guard or shebang count as new entry points. Drop-ins count; a reformatted directive doesn't.
