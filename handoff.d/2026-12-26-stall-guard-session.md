## 2026-12-26: stall guard, `tmux kill-session`

- Cause: `list-panes -s -t b` looks for a window called `b...` before a session, and tmux names a window `bash` until its program starts. So `kill-session -t b` was checked against session `a`. This is also why `test_tmux_kills_are_looked_up` failed now and then in a full suite.
- Fix: the guard asks for `b:`, which can only be a session. Pane and window IDs go through unchanged.
