## 2026-12-22 — Fetch private repos without a login

`just private-fetch [DIR] [BRANCH]` updates a checkout's `origin/<branch>` from the Gitea container on the same machine. It is read-only and leaves the working tree and local branches alone. Checkouts of private repos had been going stale because sessions on that machine hold no Gitea login.

Also corrects a date: quality framework Stage 4 was finished on 2026-12-21; only its item 4.5 was closed on 2026-12-20.
