## 2026-12-22 — Private repos fetch without a login

`just private-fetch [DIR] [BRANCH]` updates a private checkout's `origin/<branch>` from the local Gitea container, read-only. Run it before deploying from any private checkout on the workstation. If Gitea leaves this machine, the command needs a new source.
