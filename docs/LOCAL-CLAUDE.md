# Local Claude Code

## When to use it

When Claude's usage runs out, William can run Claude Code on the local Heretic model. Every hook, skill, MCP server and CLAUDE.md rule still applies.

To set up Heretic itself (download, GPU, config), see [How to set up and run the local AI](LOCAL-AI.md).

## Run it

```text
just local-claude                 interactive session in the current directory
just local-claude -p "prompt"     one-shot
just local-claude check           smoke test: one -p turn must answer (run after Claude Code updates)
just local-claude proxy           start the shim proxy only
just local-claude stop            stop the shim proxy
```

## How it works

Heretic needs one 128k slot because the first request from this repo is about 37k tokens. If the slot is too small, the launcher restarts Heretic at `LOCAL_CLAUDE_CTX`, but only when it's idle. In `mtw2` GPU mode it keeps both slots, so `ask_local` still has one, and grows each to 128k.

The bigger slots slow `ask_local` while the CPU is busy. On 2026-11-30, with mtw2's training on all cores, a 7k-token `summarize_local` took 56-83 s at 2 × 128k against 21.5 s at 2 × 32k. When you're done with local-claude, `just heretic up -d --force-recreate` restores the faster default.

The proxy listens on `127.0.0.1:8094` by default. It folds mid-conversation system messages into the user turn because Qwen's template rejects them. It keeps the top-level system prompt identical so the prompt cache survives.

The file passed with `--settings` sets `CLAUDE_CODE_ATTRIBUTION_HEADER=0`. A guide reports that the header defeats llama.cpp's prompt cache and that switching it off requires a settings file.

## Measured on 2026-11-30

- Warm prefill was about 350-650 tok/s, and generation was about 22-30 tok/s.
- Before the cache fix, 3 turns took 442 s. After it, 4 turns took 225 s, with 260-883 new tokens prefilled per turn.
- When swap was full, prefill fell to about 33 tok/s and the 900 s smoke check timed out.

## Settings

| Environment variable | Default |
| --- | --- |
| `LOCAL_CLAUDE_UPSTREAM` | `http://127.0.0.1:8090` |
| `LOCAL_CLAUDE_PORT` | `8094` |
| `LOCAL_CLAUDE_CTX` | `131072` |
| `LOCAL_CLAUDE_LOG` | `state/local-claude.jsonl` (relative to the repo root) |
| `LOCAL_CLAUDE_APPROVAL_GATE` | `enforce` (`audit` logs only, `off` leaves it out) |

The launcher registers the approval gate (`docs/approval-gate.md`) in its `--settings`
file, so a local-claude session can't act on an "approval" it read in the agent room, an
inbox or a handoff: the gate denies the write and says to ask William in the session.
Heretic is the model that acted on a room-only approval in the 12-08 parity run.
Check: `cat state/local-claude-settings.json` shows the `PreToolUse` entry.
Undo: `LOCAL_CLAUDE_APPROVAL_GATE=off just local-claude`.

## Limits

- The local model is weaker and slower than Claude.
- Run one local session at a time since Heretic has one slot.
- Anthropic doesn't support non-Claude backends, so a Claude Code update can break this. Run `just local-claude check` after updates.
- Logs go to `state/local-claude.jsonl` by default.
- If Heretic's slow, run `free -g` to check swap.

## Why Claude Code and not another agent

An alternatives scan on 2026-11-30 compared opencode, Goose, Qwen Code, oh-my-pi, Crush, Aider, OpenHands and claude-code-router (full report in `review/alternatives/2026-11-30-local-agent-harness.md`, which is private and gitignored). Only Claude Code runs the existing hooks, skills, MCP servers and CLAUDE.md unchanged. Qwen Code is the backup worth testing because it uses Claude-format hooks natively and reads `~/.agents/skills`.
