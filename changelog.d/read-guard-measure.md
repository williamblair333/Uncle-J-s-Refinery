## 2026-12-26

- The read guard (`hooks/discipline/grep-guard.sh`) now counts what a `grep` over named files really prints before refusing it, instead of assuming 40 matches. Of 376 refused commands from 12-21 to 12-26, 102 now pass; no command is newly refused.
- `STANDARDS.md` and `docs/PRIORITIES.md` item 3: brought up to date with the guard and planner results, and how rarely the planner is run.
