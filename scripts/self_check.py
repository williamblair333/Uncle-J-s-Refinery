#!/usr/bin/env python3
"""Stop hook: verify factual claims before ending a substantive turn.

Purpose: when a substantive reply is about to end the turn, block the stop once and make
the model verify its own factual claims before the user sees the turn as final.
Background: a bench (scripts/check_bench.py) found that when William asked "check yourself",
~10 of 17 second passes found a real error, mostly facts stated without reading the source.

Only text written since the last check counts, so nothing is checked twice. The bar is
SELF_CHECK_MIN_CHARS (1500) after a prompt William typed, and SELF_CHECK_WOKEN_MIN_CHARS
(2500) when a peer session, notice or heartbeat woke the turn; short replies add up to it.

Kill switch: SELF_CHECK=off (e.g. for headless `claude -p` callers). Hits are logged
(cwd and chars, no content) to ~/.claude/state/self-check.jsonl.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from workaround_scan import _is_prompt, _tail_lines, _texts  # noqa: E402

MIN_CHARS = 1500
WOKEN_MIN_CHARS = 2500
# How Claude Code writes this hook's own block into the transcript.
_CHECK_MARK = "Stop hook feedback:\nSelf-check before stopping"
# Machine-written entries that belong to the turn in progress rather than starting one.
_SAME_TURN = ("Stop hook feedback:", "Base directory for this skill")
_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)

LOG = Path(os.environ.get("SELF_CHECK_LOG")
           or Path.home() / ".claude" / "state" / "self-check.jsonl")

REASON = (
    "Self-check before stopping: go through the factual claims you wrote since the last check "
    "(what exists or doesn't, counts, dates, versions, what code or docs say, what a tool returned). "
    "For each one not backed by something you read this session, verify it now with a tool. "
    'Then reply with only the corrections you can back with evidence, each naming the evidence, '
    'or the single line "Checked: nothing to correct." '
    "Do not invent corrections; a clean check is a valid result."
)


def _unchecked(transcript: Path) -> tuple[str, bool]:
    """(assistant text since the last prompt or self-check, whether a machine woke this turn)."""
    text, woken = [], False
    try:
        lines = _tail_lines(transcript)
    except OSError:
        return "", False
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain"):
            continue
        content = (entry.get("message") or {}).get("content")
        if entry.get("type") == "assistant":
            text.extend(_texts(content))
        elif entry.get("type") == "user":
            body = "\n".join(_texts(content)).lstrip()
            if body.startswith(_CHECK_MARK):
                text = []
            elif body.startswith(_SAME_TURN):
                continue
            elif _is_prompt(entry) and not body.startswith("<task-notification"):
                text, woken = [], False
            elif body:
                woken = True
    return "\n".join(text), woken


def _substantive_text(hook: dict) -> tuple[str, bool]:
    path = hook.get("transcript_path")
    text, woken = _unchecked(Path(path)) if path else ("", False)
    if not text:
        text = hook.get("last_assistant_message") or ""
    return _FENCE_RE.sub("", text), woken


def decide(hook: dict) -> dict | None:
    if hook.get("stop_hook_active") or os.environ.get("SELF_CHECK") == "off":
        return None
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
        return None
    clean, woken = _substantive_text(hook)
    if woken:
        min_chars = int(os.environ.get("SELF_CHECK_WOKEN_MIN_CHARS", str(WOKEN_MIN_CHARS)))
    else:
        min_chars = int(os.environ.get("SELF_CHECK_MIN_CHARS", str(MIN_CHARS)))
    if len(clean) < min_chars:
        return None
    return {"decision": "block", "reason": REASON}


def _log(hook: dict, chars: int) -> None:
    log_path = Path(os.environ.get("SELF_CHECK_LOG") or LOG)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as f:
            f.write(json.dumps({"ts": round(time.time(), 1), "cwd": hook.get("cwd"), "chars": chars}) + "\n")
    except OSError:
        pass


def main(argv=None) -> int:
    try:
        hook = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(hook, dict):
        return 0
    verdict = decide(hook)
    if verdict:
        clean, _ = _substantive_text(hook)
        _log(hook, len(clean))
        print(json.dumps(verdict))
    return 0


if __name__ == "__main__":
    sys.exit(main())
