# Discipline hooks: install and check

`hooks/discipline/*.sh` are Claude Code hooks (guards and Stop checks). Each must be linked into
`~/.claude/hooks/discipline/` and named in `~/.claude/settings.json`, or it never runs.
`scripts/install-discipline-hooks.sh` does both. `install-reliability.sh` sources it, and the doctor check
`discipline-hooks` runs it on `--fix`. On 2026-12-16 a hook (handoff-watch-check.sh) was merged but never linked
or wired while the doctor said OK; this check closes that (q116).

## Runbook

### Get inputs
- The hooks: `hooks/discipline/*.sh` in this checkout.
- The hooks left unwired on purpose: `config/discipline-hooks-unwired.txt` (name, then `#` and the reason).

### Install
- Terminal: `bash scripts/install-discipline-hooks.sh` (or the whole `bash install-reliability.sh`). It links every
  hook, adds each missing settings.json entry once, and makes the PreToolUse guards fail closed. Safe to re-run.
- A merge that touches `hooks/discipline/` or this script re-runs the installer through the post-merge hook.

### Configure
- New hook: add its wiring block to `scripts/install-discipline-hooks.sh` (copy the nearest one of the same
  event), or list it in `config/discipline-hooks-unwired.txt` with the reason. `tests/test_doctor_discipline_hooks.py`
  fails until one of the two is done.
- `CLAUDE_HOME` points both the installer and the check at another `~/.claude` (tests use this).
- `self-check.sh` counts characters written since its last check, code blocks excluded. It runs at
  `SELF_CHECK_MIN_CHARS` (1500) after a prompt William typed, and at `SELF_CHECK_WOKEN_MIN_CHARS` (2500) when
  another session, a notice or a heartbeat woke the turn. `SELF_CHECK=off` turns it off. Set them under `env`
  in `~/.claude/settings.json`.
- `grep-guard.sh` lets one command read up to `GREP_GUARD_SMALL_READ` bytes (16000) of named source files, by
  its own estimate. `0` blocks every source read. Tree searches are always blocked.

### Switch one off
To see what's off now: `python3 scripts/hook_switches.py` prints a line for each, and nothing when all are on. The
healthcheck runs it too.

Two kinds. `tests/test_hook_switches.py` fails when a hook is missing here or a switch named here isn't in its code.

**A setting.** Put it under `env` in `~/.claude/settings.json`.

| Hook | Setting |
| --- | --- |
| `answer-first.sh` | `ANSWER_FIRST=off` |
| `ask-gate.sh` (also refuses "nothing is due" while `state/open-work.json` lacks a current entry for an open standard) | `ASK_GATE=off` |
| `chance-check.sh` (not wired) | `CHANCE_CHECK=off` |
| `delegate-trouble.sh` | `DELEGATE_TROUBLE=off` |
| `grep-guard.sh` | `GREP_GUARD=off` |
| `handoff-watch-check.sh` | `HANDOFF_WATCH_CHECK=off` |
| `offload-check.sh` | `OFFLOAD_CHECK=off` |
| `ram-gate.sh` (VM starts; `RAM_GATE_OFF=1` is for model loads) | `RAM_GATE=off` |
| `self-check.sh` | `SELF_CHECK=off` |
| `self-work-budget.sh` (a number sets the budget) | `SELF_WORK_BUDGET=off` |
| `stall-guard.sh` | `STALL_GUARD=off` |
| `sudo-handoff-check.sh` | `SUDO_HANDOFF_CHECK=off` |
| `tool-pick-gate.sh` | `TOOL_PICK_GATE=off` |
| `ui-steps-scan.sh` | `UI_STEPS_SCAN=off` |
| `unpushed-warn.sh` | `UNPUSHED_WARN=off` |
| `verify-before-delegate.sh` | `VERIFY_BEFORE_DELEGATE=off` |
| `workaround-scan.sh` | `WORKAROUND_SCAN=off` |

**A file, for the guards that block when they fail.** Only you can do this, in your own terminal: the guards stop a
session from touching that folder. An empty file with the guard's name switches it off, and removing the file switches
it on again. For example, `mkdir -p ~/.config/uj-guards/disabled && touch ~/.config/uj-guards/disabled/push-guard`.

Names: `credential-guard`, `delete-guard`, `edit-surface-guard`, `pipe-to-shell-guard`, `preflight-gate`,
`pretool-guard`, `publish-guard`, `push-guard`, `session-edit-guard`, `surface-write-guard`, `token-guard`.

Four hooks come from the guardrails package (`install-guardrails.sh`) and have the same kind of switch file:

| Switch file | What the hook blocks |
|---|---|
| `rm-root-guard` | `rm -rf` on `/`, `~` or `$HOME` ("Destructive delete") |
| `exfil-guard` | sending data to ngrok, webhook.site and the like ("Potential data exfiltration") |
| `bypass-flag-guard` | starting Claude Code with its permission checks off ("Cannot escalate permissions") |
| `scan-commit` | a `git commit` whose staged lines look like a password or key |

If one of these four fails, the command goes through. To see whether a machine has their switches:
`python3 scripts/upstream_guard_switches.py --check`. If it says `NO SWITCH`, run it with `--apply`. Run it with `--undo`
before the package's own uninstaller, which doesn't recognise a hook with a switch in front.

A machine set up before 2026-12-29 may lack the switch for `pipe-to-shell-guard`, and then the file does nothing. To
see: `python3 scripts/hooks_fail_closed.py --check` must say `pipe-to-shell-guard: 1 entries, 1 fail-closed`. If it
says `0 entries`, run `bash scripts/repoint-pipe-guard.sh`; if it says `missing`, run
`python3 scripts/hooks_fail_closed.py --apply`. Both take effect at the next session start.

### Verify
- Terminal: `bash scripts/refinery-doctor.sh --check discipline-hooks` (or `just doctor`) prints `OK  all
  discipline hooks linked and wired`. A gap prints `<hook>: not linked` or `<hook>: not wired`;
  `--fix --check discipline-hooks` runs the installer and checks again.
- By hand: `ls -l ~/.claude/hooks/discipline/<hook>` shows a link into this checkout, and
  `grep -c 'hooks/discipline/<hook>' ~/.claude/settings.json` prints 1 or more.
- Browser: none; these are local files.
- After an installer change (re-run on a live host must change nothing). Before:

  ```bash
  mkdir -p /tmp/hooks-check && cp ~/.claude/settings.json /tmp/hooks-check/settings.before.json && (cd ~/.claude/hooks/discipline && for f in *; do printf '%s -> %s\n' "$f" "$(readlink "$f")"; done) > /tmp/hooks-check/links.before
  ```

  Run `bash install-reliability.sh`, then after:

  ```bash
  (cd ~/.claude/hooks/discipline && for f in *; do printf '%s -> %s\n' "$f" "$(readlink "$f")"; done) > /tmp/hooks-check/links.after && cmp /tmp/hooks-check/settings.before.json ~/.claude/settings.json && cmp /tmp/hooks-check/links.before /tmp/hooks-check/links.after && jq -e '[.hooks.PreToolUse[]?.hooks[]?.command, .hooks.Stop[]?.hooks[]?.command] | group_by(.) | map(select(length > 1)) | length == 0' ~/.claude/settings.json && bash scripts/refinery-doctor.sh --check discipline-hooks
  ```

  Pass: both `cmp` silent, jq prints `true`, the doctor prints `OK`. Exit 0 overall.

### Undo
- One hook: delete its entry from `~/.claude/settings.json` (keep a copy first: `cp ~/.claude/settings.json
  ~/.claude/settings.json.bak`) and `rm ~/.claude/hooks/discipline/<hook>`. Next doctor run flags it again unless
  it is listed in `config/discipline-hooks-unwired.txt`.
- The check itself: remove `run_check discipline-hooks` from `scripts/refinery-doctor.sh`, or revert the PR.
