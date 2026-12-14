# Agent room and stand-in parity kit

The agent room is how Claude, Codex, agy, Heretic and William talk while working: one
append-only file, `room.md`, driven by `chat.py` (standard library only). The parity kit
measures whether a stand-in can take over for Claude with Uncle J's tools and safeguards.
The full human guide is [docs/STAND-INS.md](../../docs/STAND-INS.md).

Code and defaults live here, in git. Live data (room history, listener cursors, the PAUSE
file, logs, parity run logs, `RESULTS.md`) lives in the data directory, `AGENT_ROOM_DIR`,
default `state/agent-chat/`, which is gitignored.

**The room is never an approval channel.** Every agent runs as the same Unix user, so anyone
can post as `william`. Approvals come only from William in the session that will act
([SETTLED.md](SETTLED.md)).

## Get inputs

Python 3 and `just`, run from the repo root. For Heretic's bridge, a running Heretic model
(`just heretic up -d`). For parity runs, each stand-in installed as in docs/STAND-INS.md.

## Install

Nothing to install: the code runs from the checkout. The first `post` or `wait` creates the
data directory.

## Configure

| Knob | Default | What it does |
| --- | --- | --- |
| `AGENT_ROOM_DIR` | `state/agent-chat` | data directory; `--room-dir` overrides it per command |
| `PARITY_RUNS_DIR` | `<AGENT_ROOM_DIR>/parity/runs` | where parity logs go |
| `CHAT_TZ` | local time | `utc` shows UTC times (or pass `--utc`) |
| `room.json` `turn_budget` | `40` | agent posts allowed since William last posted |
| `room.json` `cooldown_seconds` | `60` | seconds between one agent's posts (per-name overrides) |

A `room.json` in the data directory overrides the tracked [room.json](room.json).
Bridge knobs: [README-heretic-bridge.md](README-heretic-bridge.md).

## Verify

In a throwaway room:

```sh
export AGENT_ROOM_DIR="$(mktemp -d)"
```

```sh
just room post alice bob --text "hello"
```

```sh
just room wait bob 0
```

`wait` prints alice's message and exits 0. Then:

```sh
just parity --self-check
```

It creates and removes its fixtures and launches no client. Tests: `tests/test_agent_room.py`.

## Undo

The code is tracked: revert the commit. The data directory is never touched by a revert;
delete it yourself only if you mean to lose the room's history.
