## 2026-12-26: the read guard measures a search before refusing it

- It guessed 40 matches per search, times the context lines. A `grep -n -A6` that printed 7 lines was refused as 22 KB. About 100 refusals a day, each costing the session a step.
- The first pass is unchanged. Only when it would refuse, the command is judged again with each plain `grep` run (1 second at most, output counted and dropped). If that second pass fails, the refusal stands.
- Only options on the `PLAIN_GREP` list are run. On some machines `grep` is ugrep, which can write files and start programs.
- Replay on the 376 real commands the old guard still refuses: 102 pass, 274 stay refused, mostly tree searches, loops and long `sed` ranges.
- An outside review found one gap, which the old guard has too: a search inside a loop is counted once, not once per turn.
- Correction to `plan-real-verdicts.md`: its "Next" is void, the verifiable-task skill has named the planner since 2026-12-23. Of 46 sessions that delegated since then, 26 loaded the skill, and few ran the planner.
