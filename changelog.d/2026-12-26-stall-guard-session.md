## 2026-12-26

- The stall guard named the wrong Claude session, or missed one, when `tmux kill-session -t NAME` also matched the start of a window's name in another session. It now looks for sessions only.
