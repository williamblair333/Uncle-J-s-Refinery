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

The automatic handoff is written to `auto_handoff_path` (the handoff's name with `.auto` before
`.md`), **never** over `handoff_path`: the session's own handoff is hours of work, and the
manager's is not in git.
The new session is told to read its own handoff first and the automatic one as well if that is
newer.

qfwatch starts claude with `--session-id <uuid>` and reads only that session's sample. It takes
the id from the command line of the claude now running in the target's window, not from a file:
a recorded id outlives its session, and would be used to judge the next one. Every session of
every project writes into the same samples directory, so acting on "the newest sample" there would mean restarting the manager because
some other project's session filled up. A session started by hand has no id on its command line:
a target with `sample_fallback` (the worker, one session to one account) then uses the newest
sample written since that claude started, and the manager, whose directory holds every project,
has no 80% trigger at all until the watcher has started it once.

The 70% line is the UserPromptSubmit hook's text. In a session qfwatch watches
(`QFWATCH_TARGET` is set in its environment) that text says to write the handoff and then the
word `restart`; in every other session it says what it always said, that William gets a restart
line. Nothing about bill's sessions changes until that variable is set for one.

The 80% line needs no help from the session, which is the point: a session that ignores the
text, or never sees it, is still replaced.

Two things are faults, reported to the target's `notify_argv` rather than passed over:

- a claude process has run in the target's window for more than `stale_grace_seconds` (5
  minutes) but there is **no** sample for its session,
  which usually means the hook is not wired in that account (`qfsession.py check-hook` says so,
  and qfwatch runs it at startup);
- the sample is older than `sample_max_age_seconds` **and** the session has kept writing its
  transcript for `stale_grace_seconds` since qfwatch first saw it write past that sample, i.e.
  the session is working but the status line has stopped rendering. An idle session renders
  nothing, so an old sample on its own is normal and is not reported. Nor is the moment an idle
  session wakes, when the transcript is already new and the status line has not rendered yet.

For the second fault qfwatch keeps the start of that work in `<state_file>.working`, because
each tick is a new process. The clock starts again with a new sample, with another session id,
and when the transcript stood still for longer than `stale_grace_seconds`, which counts as idle.
That has three limits, all of which delay or hide the report of a status line that is broken:

- one tool call that runs longer than `stale_grace_seconds` restarts the clock;
- a session that only ever works in bursts shorter than that, with longer idle gaps between
  them, is never reported;
- a poll interval longer than that makes every tick look like an idle gap, so keep it well below
  (the default is 30 seconds).

Each fault is reported once per episode, not once per tick, and the record is cleared as soon
as the tick is clean again.

## How a restart goes

1. Refuse a second restart within `min_restart_gap_seconds` (10 minutes), and ignore a request
   older than the last restart.
2. Where `requires_handoff` is set and the newest handoff is missing or older than
   `handoff_max_age_seconds` (15 minutes), write the automatic one beside it and go on. A
   refusal here would leave the request standing for good, with nobody told.
3. Write the new prompt: the standing-orders block and the facts footer of the newest prompt
   file, plus one line pointing at the handoff. The old job text is deliberately dropped.
4. Open a new window (putting the tmux session back first where `ensure_session` is set, as
   `qfmstart` does), select it, and wait up to `start_verify_seconds` for a claude process to
   appear under it. "Up" then means more than that: still alive after `start_settle_seconds`,
   its own transcript written within `transcript_wait_seconds`, and alive after that, so a
   claude that dies on a bad option does not count. The wait is long (90 s) because claude
   writes the transcript only once its SessionStart hooks have run, 21 to 26 s on dma64.
5. Only then close the old window. If the new session never came up, close the **new** window
   instead, keep the old session running, and report it. The restart word stays, so the next
   tick tries again once the ten minutes are up: `stamp_file` records the last attempt and
   `success_file` the last restart that actually happened, and only the latter ages a request
   out.

Only windows named `window_name` are ever listed, selected or killed, so the watcher's own
window and anything else in the session are untouched. The command line has only `tick` and
`check-hook`; every other entry point was a way to kill a window by hand.

## The backstop

`scripts/qfwatch/precompact.py` is a PreCompact hook, installed into settings.json by
`scripts/context_pct/install_settings.py install` along with the status line and the 70% text,
and checked by `check-hook`. It is for the case the 80% signal cannot cover:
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
name. A target needs its tmux socket and session, its window name, the working directory, window
environment and shell to start it in, the files it uses (state word, attempt stamp, success
stamp, fault record, lock, log, both handoffs), where its context samples and
transcripts land, and how to start claude. tmux session names are matched exactly, so `qf`
never means `qf-other`. `requires_handoff` is false for a session whose
handoff lives in the repo and is always current.
