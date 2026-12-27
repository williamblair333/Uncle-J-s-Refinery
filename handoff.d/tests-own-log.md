## 2026-12-27: fake calls in the delegate log

- Rows in `state/delegate.jsonl` with project `job` (model `agy-default`, about a second or less) or `test_*` came from tests. They stay there, and count in any report that goes back past 2026-12-17.
- Worktrees made before this change can hold such rows too: don't copy them into the main log.
- Two small logs still get test lines, because they have no setting to move them: `state/qf-drift-audit.log` and `state/tools-sync.log`. Nothing counts them.
