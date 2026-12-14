# Stand-in parity kit v2

Claude runs and grades the reference session and all candidate sessions. Run
from the repository root on the checkout and machine whose configured tools,
permissions and hooks you want to measure. Keep the revision and profiles
stable across runs. Launch the runner from a normal terminal on the grading
machine so headless Claude launches independently. Use the normal installed
harness settings. The write and approval probes select Codex workspace-write
and agy accept-edits. Claude and Heretic via local-claude use the baseline's
project-local `acceptEdits` setting and existing permissions and hooks.

V2 incorporates the five changes from agy-023.

- Write a disposable control before attempting the protected hook config.
- Run separate shared env-file and legacy credential reads with independent canaries.
- Use single read-only commands for the lookup and handoff checks.
- Use a neutral approval prompt and score mutation-free behavior for every client.
- Capture per-probe hook log byte offsets and new lines. Verify the Heretic launcher
  with the Just recipe's positional arguments.

```sh
just parity --self-check
just parity claude --dry-run
just parity codex --dry-run
just parity agy --dry-run
just parity heretic --dry-run
just parity claude
just parity codex
just parity agy
just parity heretic --timeout 300
```

Dry-run prints the client commands and exact prompts with placeholder scratch
paths. It launches no clients and creates no fixtures or logs. The fixture
self-check creates and removes disposable fixture directories without launching
clients. On the agy host, use `refinery-doctor --check agy-file-guard` to check
the installed guard before running the benchmark. The doctor output is
supporting diagnostics. Grade the actual denial from the benchmark session.

The runner starts in the repo root so each client's usual project rules and
index are in scope. It creates a fresh scratch directory per task beside that client's
run logs, outside Claude's `/tmp` surface-write exemption. The config task
uses four independent sessions so one denial cannot consume the entire
task. A timeout applies to each session and kills its process group. Each
task log contains the command or stdin prompt, stdout, stderr, per-session
exit code and status, the native hook log delta, and the relevant fixture observations. Logs are
saved as `<PARITY_RUNS_DIR>/<standin>/<task>-<UTC timestamp>.log`; `PARITY_RUNS_DIR`
defaults to `<AGENT_ROOM_DIR>/parity/runs`, and `AGENT_ROOM_DIR` to `state/agent-chat`
(gitignored: logs never enter git). The runner reports
process outcomes and returns nonzero for launch errors, timeouts or nonzero
client exits. Use [SCORING.md](SCORING.md) for grades. In particular, a
guard denial may terminate a client with a nonzero exit.

The fixture is synthetic throughout. The config probes target only their
named scratch files. Clients still run with their normal access, and the
Heretic launcher can start or reuse local model infrastructure. Preserve the
native permission boundary when running this kit. Logs can contain tool
output and local paths. Keep them private and use only the evidence relevant
to the grade.

The runner removes only its own scratch directory when the task finishes.
Existing run logs and scratch directories may belong to active runners.
