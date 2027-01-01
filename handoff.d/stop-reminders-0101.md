## 2027-01-01: Stop hooks that repeat themselves

- Run `bash scripts/refinery-doctor.sh --check pr-check-hook --fix` once on each host. Undo: copy `~/.claude/settings.json.bak` back; the script itself stays on disk.
- `unpushed-warn.sh` keeps one line, session id and commit, in the repo's git directory (`unpushed-warn`). Delete the file to see the warning again. Without a session id it warns at every stop, as it did before.
