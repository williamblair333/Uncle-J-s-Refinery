## 2027-01-02: the PR gate follows a leading `cd`

- `pr-gate-guard.sh` checks the folder in a plain `cd PATH` at the start of the command. With a second `cd`, a variable or a path that isn't there it checks the session's folder, as before.
