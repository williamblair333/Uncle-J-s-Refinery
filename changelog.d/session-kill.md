## 2026-12-26: an agent is stopped before it kills other Claude sessions

- **Added:** the stall guard looks at what runs under the target of a `kill`, `pkill`, `killall` or `tmux kill-…`. If that ends another Claude session, the command is stopped once, with each session's folder, so the agent can warn it first. The same command then goes through. On 2026-11-06 killing the terminal ended seven other sessions. Process groups, `kill -1` and tmux's "all but this one" count too. Not seen: a PID in a variable, a kill over ssh, a script that kills.
