# Tool requests for Uncle J

Other projects use the Refinery's tools (ComfyUI and `comfy_job.py`, the delegate MCP,
hooks, skills) freely. To change one:

- **Small fix or addition:** do it yourself in your own worktree
  (`git -C /opt/proj/Uncle-J-s-Refinery worktree add ../Uncle-J-s-Refinery-<topic> -b <branch> origin/main`),
  run `just test` there, open a Gitea PR and send Uncle J its number. Uncle J reviews and merges.
- **Bigger ask** (a new capability, model downloads, GPU scheduling): message the Uncle J
  session if it's live (ListAgents, then SendMessage). If it isn't, write the request here as
  `<YYYY-MM-DD>-<project>-<topic>.md`: what you need, why, what you tried, and what done
  looks like. Uncle J sees open requests at session start.

Never edit the main checkout at /opt/proj/Uncle-J-s-Refinery directly; session-edit-guard
blocks it. Request files are gitignored (they may hold project details; the repo is mirrored
publicly). Answered ones move to `requests/done/`.
