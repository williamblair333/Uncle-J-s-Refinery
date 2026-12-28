"""The backstop: when auto compaction starts anyway, leave a handoff and ask for a restart.

Wired as a PreCompact hook. It does nothing unless QFWATCH_TARGET names a target in
config/qfwatch.json, so a session without that variable - every one of bill's - is untouched.

What Claude Code's hooks documentation says about PreCompact
(https://code.claude.com/docs/en/hooks, read 2026-12-28):
  - "PreCompact hooks receive `trigger` and `custom_instructions`. For `manual`,
    `custom_instructions` contains what the user passes into `/compact` and is `null` when they
    pass nothing. For `auto`, `custom_instructions` is `null`." Plus the common fields, among
    them `transcript_path`.
  - Its row of the exit-code table reads "PreCompact | Yes | Blocks compaction", so exit 2 stops
    the compaction and the stderr text is the message.
  - "When a PreCompact hook exits 0 and doesn't block, Claude Code uses its stdout as
    instructions for the compaction summary."

Only automatic compaction is blocked, and only for precompact_block_seconds from the first
attempt: a restart needs about a minute, and auto compaction is retried within seconds. When
that window runs out the compaction is allowed through, with the handoff named in the summary
instructions, and the manager is told the restart did not happen.

Blocking assumes the auto-compact window is smaller than the model's real context window, which
is config/qfwatch.json's note on precompact_block_seconds: set it to 0 where that is not true.
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import qfsession  # noqa: E402


def main():
    name = os.environ.get("QFWATCH_TARGET", "").strip()
    if not name:
        return 0
    try:
        event = json.loads(sys.stdin.read() or "{}")
        config = qfsession.load_config()
        target = config["targets"][name]
    except (ValueError, KeyError, OSError) as exc:
        print(f"qfwatch backstop: {exc}", file=sys.stderr)
        return 0
    if event.get("trigger") != "auto":
        return 0

    block_for = qfsession.number(config, "precompact_block_seconds")
    first_path = Path(target["state_file"]).with_name("precompact-first.txt")
    now = time.time()
    try:
        first = float(first_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        first = 0.0
    if now - first > block_for + 60:     # a new episode, not a retry inside this one
        # The grace minute keeps the give-up path below from being read as a fresh start.
        first = now
        qfsession.write_file(first_path, f"{int(now)}\n")

    age = qfsession.handoff_age(target)
    limit = qfsession.number(config, "handoff_max_age_seconds")
    if age is None or age > limit:
        path = qfsession.build_handoff(target, "auto compaction was starting",
                                       transcript=event.get("transcript_path"))
        qfsession.log(target, f"backstop wrote the automatic handoff to {path}")
    qfsession.write_file(target["state_file"], "restart\n")
    qfsession.log(target, "backstop asked qfwatch for a restart")

    if block_for <= 0:
        print("The session is about to be replaced. Keep the open work: see "
              f"{target['handoff_path']} and {target['auto_handoff_path']}.")
        return 0
    if now - first < block_for:
        print("Auto compaction held off: the handoff is written and qfwatch is restarting this "
              f"session (held since {time.strftime('%F %T', time.localtime(first))}, up to "
              f"{int(block_for / 60)} minutes). Carry on with the current step meanwhile.",
              file=sys.stderr)
        return 2

    qfsession.notify(target, "qfwatch's backstop gave up holding off compaction",
                     f"Automatic compaction was held off for {int(block_for / 60)} minutes from "
                     f"{time.strftime('%F %T', time.localtime(first))} and no restart happened, "
                     "so this session is compacting. The handoff is at "
                     f"{target['auto_handoff_path']}. "
                     "Check that qfwatch is running for this target.")
    qfsession.log(target, "backstop let the compaction through; the restart never came")
    print(f"Keep every open thread: the handoff is at {target['auto_handoff_path']} and the "
          f"session's own at {target['handoff_path']}. Summarise "
          "the job in hand, its next step, every open PR with its head SHA, which watchers were "
          "armed, and any mail not yet answered.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
