# approval-watch

A protected-path PR (workflows, `docs/quality-framework/**`, `.quality/**`) can only merge after William approves it
in the Gitea web page and a manager runs `break_glass.py`. `just approval-watch <owner>/<repo> <pr>`
(`scripts/qf_approval_watch.py`) does the waiting and the merging, so William never has to come back and say "done".

It pins the PR head when it starts, then waits for **bill's approval** on that head. Either of these counts:

- **A review:** bill's latest APPROVED or REQUEST_CHANGES review is APPROVED on the pinned head, and Gitea hasn't
  marked it stale or dismissed.
- **Auto-merge:** "merge when checks succeed", scheduled by bill after the head's last push and not cancelled since.
  A later request-changes review vetoes it.

bill can't approve his own PRs, which is most of them (Gitea answers 422), so auto-merge is the usual route. On
Gitea 28.4.0 a schedule shows only in the PR timeline, and a push doesn't cancel it. That's why the watcher binds it to
the head's push entry.

Once approved, it waits for the head's combined status to be `success`. It then re-reads the PR, the approval and CI,
and runs `break_glass.py --head <sha>` with a reason that names the approval. break_glass.py holds the per-repo lock
and merges only that head. After the merge it checks
that the merged head is the approved one.

The `handoff-watch-check` Stop hook enforces it. A last message that hands William a `.../pulls/N` link next to the word
"approve" is blocked once, unless an approval-watch for N is running. A watcher counts if it's a live Monitor or
background Bash started since his last message, or a process on the host.

## Runbook

### Get inputs

- `<owner>/<repo>` and the PR number. The watcher reads the head itself; `--head <sha>` pins one explicitly.
- A Gitea token for bill. `git credential fill` gets it for the host in `GITEA_URL` (default
  `https://gitea.home.arpa`), or you can set `GITEA_TOKEN`. The token needs `read:issue`, because the auto-merge
  entries live in the issue timeline. The live token has it.

### Install

Nothing to install: `just approval-watch` runs `python3 scripts/qf_approval_watch.py` from this checkout. The Stop hook is the existing
`hooks/discipline/handoff-watch-check.sh`, which `scripts/install-discipline-hooks.sh` already wires.

### Configure

- `--approver` (default `bill`): whose review or schedule counts.
- `--deadline-min` (default 360): how long to wait for approval plus green CI before giving up (exit 6).
- `--interval` (default 30): seconds between polls.
- `--dry-run`: stop just before `break_glass.py` and print what it would run.
- `HANDOFF_WATCH_CHECK=off` turns the Stop hook off for one session.

Start it right after handing William the link, in the background, so its lines reach the session:

```
just approval-watch bill/Uncle-J-s-Refinery 809
```

### Verify

- It prints one line per state change: "not approved yet", then "approved: ...; CI pending", then "running
  break_glass.py", then "MERGED ...".
- Exit codes:
  - 0: merged.
  - 3: the PR was closed.
  - 4: the head moved, or the approval was withdrawn. Ask again.
  - 5: CI failed.
  - 6: the deadline passed.
  - 7: `break_glass.py` failed. If it says PROTECTION NOT RESTORED, restore it now.
  - 8: a Gitea auth or API error.
  - 9: it merged, but the merged head isn't the approved one. Check it now.
- By hand: open `https://gitea.home.arpa/<owner>/<repo>/pulls/<N>` and check that it shows merged. Then check that the
  branch protection rule under Settings → Branches matches its saved copy in `~/.local/state/quality-framework/`.
  From a terminal, `curl -s -H "Authorization: token $T" https://gitea.home.arpa/api/v1/repos/<owner>/<repo>/pulls/<N>`
  shows `"merged":true`.
- Tests: `tests/test_qf_approval_watch.py`, which runs the real chain on a throwaway `gitea:28.4.0` container when
  docker has the image, and `tests/test_handoff_watch_check.py`.

### Undo

- Before it merges: stop it (TaskStop, or Ctrl-C, or `kill` its pid). It has changed nothing.
- After it merges: it's an ordinary merge. Revert it with a normal PR (`git revert -m 1 <merge sha>`). The protection rule was
  restored by `break_glass.py`. If exit 7 said it wasn't, PATCH the saved rule back:
  `python3 docs/quality-framework/break_glass.py` keeps the copy under `~/.local/state/quality-framework/`.
- To remove the feature: drop the `approval-watch` recipe from the `justfile` and the approval check from
  `scripts/handoff_watch_check.py` (the `_unwatched_approvals` call in `decide`).
