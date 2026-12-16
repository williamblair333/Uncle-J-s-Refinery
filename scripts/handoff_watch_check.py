#!/usr/bin/env python3
"""Stop once when a run file that logs to william-run.log is handed over with no watch armed.

The manager hands William `bash ~/<file>` scripts whose output lands in william-run.log, and
must be watching that log (a Monitor, or a background Bash wait) when it does, or a failed run
goes unnoticed until William asks. A memory note failed three times (2026-12-16), so this
checks it: the final message names such a file in code, and no watch on the log was started
since William's last message -> block once with the fix.
"""

import json
import os
from pathlib import Path
import re
import stat
import sys
import time

LOG_NAME = "william-run.log"
MAX_BYTES = 1_000_000
_FENCE = re.compile(r"^\s*(```|~~~)")
_INLINE = re.compile(r"`([^`\n]+)`")
_COMMAND = re.compile(
    r"(?:^|[\s;&|(])(?:sudo\s+(?:-\S+\s+)*)?bash\s+(?:-\S+\s+)*"
    r"((?:~|\$HOME|\$\{HOME\}|/home/[^/\s]+)/[^\s;&|)<>`'\"]+)"
)


def _code_spans(text: str):
    """Fenced block lines and inline code, skipping block quotes."""
    fence = None
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if marker:
            fence = None if fence else marker[1]
            continue
        if fence:
            yield line
        elif not line.lstrip().startswith(">"):
            yield from _INLINE.findall(line)


def _resolve(word: str) -> Path:
    for prefix in ("~/", "$HOME/", "${HOME}/"):
        if word.startswith(prefix):
            return Path.home() / word[len(prefix):]
    return Path(word)


def _logs_there(path: Path) -> bool:
    """True if `path` is a regular file of at most 1 MB that mentions the run log."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return False
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return False
        return LOG_NAME.encode() in f.read(MAX_BYTES)


def _handed_files(text: str) -> list[str]:
    found = []
    for span in _code_spans(text):
        for word in _COMMAND.findall(span):
            if word not in found and _logs_there(_resolve(word)):
                found.append(word)
    return found


def _entries(transcript: Path) -> list[dict]:
    from workaround_scan import _tail_lines
    out = []
    for line in _tail_lines(transcript):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            out.append(entry)
    return out


# Background-task and Monitor events reach the transcript as user-type entries. They aren't William
# talking, so a watch armed before one of them still counts (q119, 12-16 13:24 false positive).
_NOTIFICATION_PREFIXES = ("<task-notification", "[SYSTEM NOTIFICATION")


def _is_williams_message(entry: dict) -> bool:
    from workaround_scan import _is_prompt, _texts
    if not _is_prompt(entry):
        return False
    texts = _texts((entry.get("message") or {}).get("content"))
    first = next((t for t in texts if t.strip()), "")
    return not first.lstrip().startswith(_NOTIFICATION_PREFIXES)


def _watch_armed(entries: list[dict]) -> bool:
    """A Monitor or background Bash naming the log, started after William's last message."""
    last = max((i for i, e in enumerate(entries) if _is_williams_message(e)), default=-1)
    for entry in entries[last + 1:]:
        if entry.get("type") != "assistant":
            continue
        for block in (entry.get("message") or {}).get("content") or []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            inp = block.get("input") or {}
            watch = block.get("name") == "Monitor" or (
                block.get("name") == "Bash" and inp.get("run_in_background") is True)
            if watch and LOG_NAME in json.dumps(inp):
                return True
    return False


def _last_assistant(entries: list[dict]) -> str:
    from workaround_scan import _texts
    for entry in reversed(entries):
        if entry.get("type") == "assistant":
            text = "\n".join(_texts((entry.get("message") or {}).get("content")))
            if text:
                return text
    return ""


def _log(hook: dict, **fields) -> None:
    path = Path(os.environ.get("HANDOFF_WATCH_LOG")
                or Path.home() / ".claude" / "state" / "handoff-watch.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as log:
        log.write(json.dumps({"ts": round(time.time(), 1), "cwd": hook.get("cwd"),
                              **fields}) + "\n")


def decide(hook: dict) -> dict | None:
    try:
        if hook.get("stop_hook_active") or os.environ.get("HANDOFF_WATCH_CHECK") == "off":
            return None
        if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
            return None
        if not hook.get("transcript_path"):
            return None  # can't see the tool calls, so can't judge: stay quiet
        entries = _entries(Path(hook["transcript_path"]))
        text = hook.get("last_assistant_message") or _last_assistant(entries)
        files = _handed_files(text)
        if not files or _watch_armed(entries):
            return None
        _log(hook, files=files)
        return {"decision": "block", "reason": "\n".join(
            f"{name} writes {LOG_NAME}: arm a Monitor on {LOG_NAME} for its === marker "
            "before handing it over." for name in files)}
    except Exception as error:
        # Fail open, but leave a trace: a silently broken hook brings the old miss back.
        try:
            _log(hook, error=type(error).__name__)
        except Exception:
            pass
        return None


def main() -> int:
    try:
        verdict = decide(json.load(sys.stdin))
        if verdict:
            print(json.dumps(verdict))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
