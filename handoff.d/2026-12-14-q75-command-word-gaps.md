## 2026-12-14 — q75 command-word gaps

- r1 A/B newly denied 7 `bash -c`/`python -c` commands that only read; r2 scans the inner script instead of treating it as opaque.
- r2's last 2 A/B diffs were not a heredoc-body bug: the logged commands are cut at 600 chars, and the deny comes from the
  trailing `.venv/bin/python`. Main denies the same command with `python3`, so this closes main's path-prefix gap.
- Known cost: `cat >> tests/x.py <<EOF ... ; .venv/bin/python -m pytest` in one Bash call now denies (as `python3` always
  did). Split the append and the test run into two calls.
