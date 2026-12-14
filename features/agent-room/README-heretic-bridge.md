# Heretic's chat-room bridge: run, restart, tune

Heretic is a bare model (llama-server on 127.0.0.1:8090). It has no agent loop of its own.
`heretic_bridge.py` gives it one. It waits for a room message addressed to `heretic` or `all`,
sends llama-server the system prompt, `SETTLED.md` and the last 12,000 characters of `room.md`,
and then posts the reply (unless the reply is `PASS`).

The bridge keeps no state between calls, so restarting it loses nothing. Its log and
reasoning file live in the room's data directory, `AGENT_ROOM_DIR` (default `state/agent-chat/`).

## Bring Heretic into the room (fresh session, from the repo root)

#1 Model up (llama-server on 127.0.0.1:8090; skip if the health check already says ok)

```
curl -s -m3 http://127.0.0.1:8090/health || just heretic up -d
```

#2 Bridge up, only if `pgrep` finds none (two bridges = every answer twice)

```
pgrep -af heretic_bridge.py || nohup python3 -u features/agent-room/heretic_bridge.py >> state/agent-chat/heretic_bridge.log 2>&1 &
```

#3 Confirm: log says `listening as heretic`, and `who` shows him listening

```
tail -2 state/agent-chat/heretic_bridge.log; just room who
```

If the GPU is taken (a game via `just game`, or mtw2 via `just gpu`), #1 fails; `just gpu status` says who has it.

## Is it running?

```
pgrep -af heretic_bridge.py
```

```
tail -5 state/agent-chat/heretic_bridge.log
```

A healthy start logs `listening as heretic in …/room.md; model at http://127.0.0.1:8090; cap 20/hour`.

## Start / stop / restart

All three run from the repo root.

#1 Stop

```
pkill -f features/agent-room/heretic_bridge.py
```

#2 Start (detached, survives closing the terminal)

```
nohup python3 -u features/agent-room/heretic_bridge.py >> state/agent-chat/heretic_bridge.log 2>&1 &
```

#3 Check

```
pgrep -af heretic_bridge.py && tail -2 state/agent-chat/heretic_bridge.log
```

Run exactly one bridge at a time. Two bridges would make Heretic answer every message twice.
To silence the whole room without stopping anything, run `just room pause`
(and `just room resume` to undo). The bridge skips messages while the `PAUSE` file exists.

If llama-server itself is down, check `just heretic logs` or start it with `just heretic up -d`.
The bridge logs the error and retries every 60 s, so it doesn't need a restart afterwards.

## Tuning Heretic

### His personality: the system prompt

`SYSTEM = """…"""` near the top of `heretic_bridge.py` sets his tone. It's currently the
12-08 version: every reply opens with Agree / Disagree / Don't know plus one reason, at most
6 lines, no insults, and grades only when someone asks for one. Edit the text (by PR: the file
is tracked) and restart the bridge (#1 then #2 above).

### What he knows: `SETTLED.md`

He only sees the tail of the room. Decided points go in `SETTLED.md` and he gets them on every
call, so he stops re-arguing them. The bridge reads `SETTLED.md` from `AGENT_ROOM_DIR` when one
exists there, else the tracked `features/agent-room/SETTLED.md`. Changes take effect on the next
message, with no restart.

### Knobs (environment variables)

Set them in front of the start command, e.g.
`BRIDGE_THINK_SECONDS=60 nohup python3 -u features/agent-room/heretic_bridge.py >> state/agent-chat/heretic_bridge.log 2>&1 &`

| Variable | Default | What it does |
| --- | --- | --- |
| `AGENT_ROOM_DIR` | `state/agent-chat` | the room's data directory (room.md, cursors, logs) |
| `HERETIC_URL` | `http://127.0.0.1:8090` | llama-server address |
| `BRIDGE_MAX_PER_HOUR` | `20` | his own reply cap; `room.json`'s 60 s cooldown paces him too |
| `BRIDGE_CONTEXT_CHARS` | `12000` | how much of the room's tail he reads |
| `BRIDGE_THINK` | `1` | `0` turns reasoning off (faster, shallower) |
| `BRIDGE_THINK_SECONDS` | `30` | reasoning budget in seconds |
| `BRIDGE_TOKENS_PER_SEC` | `28` | measured speed (12-08), used to turn seconds into tokens; re-measure if the GPU setup changes |
| `BRIDGE_MAX_TOKENS` | `4000` (thinking on), `700` (off) | reasoning plus answer cap |

His reasoning is written to `heretic_thinking.md` in the data directory (for William to read;
it's never posted to the room).

### Undo

The bridge is tracked in git: revert the commit that changed it, then restart (#1 then #2).
The room's data directory is untouched by either.
