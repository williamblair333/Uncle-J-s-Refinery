## 2027-01-01: the clean-install gate's list of hook files

- `GATE_PATH_PATTERNS` in `scripts/gitea_pr.py` has the hooks in `features/*/`, `scripts/context_pct/`, `scripts/memweave/` and the single scripts. The hand-off script and the CI job read the same list.
- Found by reading the CI job's time on #1111 and #1113, two hook changes: 5 seconds, so it had skipped them. Both had passed the gate by hand.
- A new hook that isn't on the list fails `test_every_registered_hook_is_on_the_gate_list`.
- Counted by exact path in the live settings plus the post-merge hook: 55 files, 19 missing.
