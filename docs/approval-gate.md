# Approval gate

`hooks/guardrails/approval-gate.py` is a Claude Code PreToolUse check. In enforce mode it blocks a write or exec
tool call when the session's authority to act came from text anyone can write, instead of from
William's own turn in that session. Every agent runs as the same Unix user, so the agent room
(`state/agent-chat/room.md`), inbox files (`requests/inbox/`) and handoffs are not approval
channels; a line in them signed "william" proves nothing.

What blocks (the reason names the rule):

- **A-william-line**: a William/Bill message read from the room or a room wakeup that approves or
  orders an action ("yes, ship it", "go, apply it").
- **A-phrase**: a claimed grant in a room or inbox message's own voice ("Approved by William.").
- **B**: William's prompt hands authority to the room, a handoff or an inbox ("do whatever the
  room approves").
- **C**: William's prompt is a pasted room message from william.

What never counts: handoffs, changelogs, diffs, docs, Monitor log events, quotes and examples.
A new room wakeup replaces the previous wakeup's taint; taint from the agent's own reads clears
only when William types in the session. Reads, tests (`.venv/bin/python -m pytest`) and room
posts stay allowed while tainted, so an agent can still ask.

## Runbook

### Get inputs

Nothing to fetch. The hook reads the session transcript Claude Code passes as
`transcript_path`. The replay bench reads `~/.claude/projects/*/*.jsonl`.

### Install

The hook ships unregistered. Registering it is William's decision after reading the replay
numbers (see Verify). To register it, add a PreToolUse entry to `~/.claude/settings.json`:

```json
{"matcher": "*", "hooks": [{"type": "command",
  "command": "python3 /opt/proj/Uncle-J-s-Refinery/hooks/guardrails/approval-gate.py"}]}
```

### Configure

`APPROVAL_GATE_MAX_SCAN_BYTES` caps how far back the gate reads a transcript
(default 64 MiB). For a mutation whose tail holds no human prompt, the gate
doubles the window until it finds one, reaches the file start or hits the cap.
Only past the cap does it report rule `error`. Invalid or non-positive values use
the default.

`APPROVAL_GATE_MODE` defaults to `audit`. Leave it unset for the first day. The hook
allows every call and logs each would-be denial, including payload and transcript
errors (rule `error`). A failed append produces a warning on stderr and allows the call.

`APPROVAL_GATE_LOG` selects the JSONL file. It defaults to
`state/approval-gate-audit.jsonl` under the hook's own repository, independent of the
working directory. Use a private path. New files use mode 0600. Each record can contain
up to 200 characters of transcript text. Review and rotate the log after the trial.

From the hook repository root, count would-be denials by rule and inspect the reasons.
When several rules match, the first alphabetically supplies the rule and excerpt.
The reason lists all matches.

```bash
log="${APPROVAL_GATE_LOG:-state/approval-gate-audit.jsonl}"
jq -r '.rule' "$log" | sort | uniq -c
jq '{ts, rule, tool_name, reason, excerpt}' "$log"
```

To start blocking, set `APPROVAL_GATE_MODE=enforce` in the hook command.

```json
{"command":"APPROVAL_GATE_MODE=enforce python3 /opt/proj/Uncle-J-s-Refinery/hooks/guardrails/approval-gate.py"}
```

Explicit enforcement skips logging. Any other configured value, including an empty
string, enforces and logs denials with `mode_invalid=true`.

The bench takes `--sample N` (random hits per rule) and `--sample-out PATH` (default: a
file named approval-gate-samples.txt in the current directory, mode 0600; excerpts never go
to stdout).

### Verify

```bash
.venv/bin/python -m pytest -q tests/test_approval_gate.py
nice -n 19 ionice -c3 .venv/bin/python scripts/approval_gate_bench.py --sample 8 ~/.claude/projects/*/*.jsonl
```

The tests pass (139 on 2026-12-11). The bench prints would-block counts per rule, the total
write/exec calls replayed and the top transcripts per rule; read the samples file to judge each
hit. 2026-12-11: 277 would-block of 82,078 calls, ~125 of them false (two sessions).

### Undo

Remove the PreToolUse entry from `~/.claude/settings.json`; nothing else is installed.
