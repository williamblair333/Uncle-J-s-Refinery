# qfwatch: replacing a long session before its context fills

A Claude session that runs for days eventually compacts, and a compacted session loses the
thread of the job it was on. qfwatch watches one session and replaces it with a fresh one that
starts from a handoff instead.

```bash
bash scripts/qfwatch/qfwatch.sh                      # the QF manager, in William's terminal
bash scripts/qfwatch/qfwatch.sh --target worker      # the QF worker, as the agent user
bash scripts/qfwatch/qfwatch.sh --target worker 120  # a different interval, in seconds
bash scripts/qfwatch/qfwatch.sh --target worker --window   # start it in its own tmux window
```

It needs no sudo and no second account: the watcher for a target runs as the user that owns
that session, in a window of the same tmux session.

## What it watches

Two signals, both from `config/qfwatch.json`:

| Signal | Where it comes from | Who writes the handoff |
| --- | --- | --- |
| the word `restart` in the target's state file | the session itself, at `threshold_pct` (70%) | the session |
| a context sample at `restart_pct` (80%) or more | `scripts/context_pct/statusline.py` | qfwatch |

The 70% line is the UserPromptSubmit hook's text. In a session qfwatch watches
(`QFWATCH_TARGET` is set in its environment) that text says to write the handoff and then the
word `restart`; in every other session it says what it always said, that William gets a restart
line. Nothing about bill's sessions changes until that variable is set for one.

The 80% line needs no help from the session, which is the point: a session that ignores the
text, or never sees it, is still replaced.

Two things are faults, reported to the target's `notify_argv` rather than passed over:

- a claude process runs in the target's window but there is **no** context sample, which almost
  always means the hook is not wired in that account (`qfsession.py check-hook` says so, and
  qfwatch runs it at startup);
- the newest sample is older than `sample_max_age_seconds` while a claude runs.

## How a restart goes

1. Refuse unless a handoff exists and is newer than `handoff_max_age_seconds` (15 minutes).
   The 80% signal and the backstop write one first, so they pass this by having done the work.
2. Refuse a second restart within `min_restart_gap_seconds` (10 minutes), and ignore a request
   older than the last restart.
3. Write the new prompt: the standing-orders block and the facts footer of the newest prompt
   file, plus one line pointing at the handoff. The old job text is deliberately dropped.
4. Open a new window, select it, and wait up to `start_verify_seconds` for a claude process to
   appear under it.
5. Only then close the old window. If no claude appeared, close the **new** window instead,
   keep the old session running, and report it.

Only windows named `window_name` are ever listed, selected or killed, so the watcher's own
window and anything else in the session are untouched. `qfsession.py close --dry-run` prints
what it would close without closing it.

## The backstop

`scripts/qfwatch/precompact.py` is a PreCompact hook for the case the 80% signal cannot cover:
one turn that crosses the limit and compacts before the next poll. On automatic compaction, in
a session where `QFWATCH_TARGET` is set, it writes the handoff (if the session wrote none), asks
for a restart, and then blocks the compaction for up to `precompact_block_seconds` (5 minutes)
from the first attempt, because auto compaction is retried within seconds and a restart needs
about a minute. When that window runs out it lets the compaction through, names the handoff in
the compaction instructions, and reports that the restart never came.

Blocking assumes the auto-compact window is smaller than the model's real context window; where
it is not, a block makes the request fail, so set `precompact_block_seconds` to 0 there.

Manual `/compact` is never blocked, and a session without `QFWATCH_TARGET` never reaches any of
this.

## Adding a session

Add a target to `config/qfwatch.json`. Nothing in the code knows a path, a socket or a window
name. A target needs its tmux socket and session, its window name, the working directory and
window environment to start it in, the files it uses (state word, restart stamp, lock, log,
handoff), where its context samples land, and how to start claude. `requires_handoff` is false
for a session whose handoff lives in the repo and is always current.
