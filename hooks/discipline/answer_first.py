"""answer-first: a session must answer William before its next tool call.

William can type while a session is working. Claude Code hands that message to the model between
tool calls, and the model often keeps working: over 2026-12-07..21, 93 of 152 such messages got
more tool calls before any visible text (autark 95221db9 worked through "why are you defying me?").

The rule: after a human mid-turn message, tool calls are refused until the session has written
visible text. A reply in the same response as the tool call counts if its text was kept. Any text
counts: this can't judge whether the answer is a good one, only that he got one.

Claude Code sometimes keeps only a one-line summary of text written next to a tool call: a
`thinking` block in a record with thinkingDisplay "updates", and no `text` block (seen 2026-12-22,
2.1.354; how often is not known, ordinary progress notes look the same). The summary drops commands
and details, so it doesn't count, and the refusal asks for a reply without a tool call.

It reads the transcript: a `queued_command` attachment with origin "human" opens the wait, and
the next assistant text or the next normal prompt closes it. Messages from other sessions and
background notices don't count.

Claude Code writes a message's records together, about 90 ms after its PreToolUse hooks start
(13 of 13 calls, 2.1.353), even text that streamed seconds earlier. So before refusing, the hook
waits for this call's own record and judges again; otherwise it refuses sessions that did answer.

It fails open: no transcript, an unknown format or any error lets the call through, and one
message can refuse at most MAX_DENIALS calls. Off switch: ANSWER_FIRST=off.

    answer_first.py               hook mode, JSON on stdin, exit 2 = refuse
    answer_first.py --bench DAYS  how often it would fire on real transcripts
"""

import glob
import hashlib
import json
import os
import sys
import time
from pathlib import Path

TAIL_BYTES = 16 * 1024 * 1024  # a pasted picture sits inside the message's own record
MAX_DENIALS = 6
STATE_KEEP_DAYS = 7
RECORD_WAIT_SECONDS = 2  # the installer gives the hook 10
ASKS_WILLIAM = {"AskUserQuestion"}  # already a visible reply


def text_of(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    return " ".join(b.get("text") or "" for b in content
                    if isinstance(b, dict) and b.get("type") == "text").strip()


def human_midturn(record: dict) -> dict | None:
    """The waiting message in this record, if it is one William typed mid-turn."""
    a = record.get("attachment")
    if not isinstance(a, dict) or a.get("type") != "queued_command" or a.get("commandMode") != "prompt":
        return None
    origin = a.get("origin")
    if not isinstance(origin, dict) or origin.get("kind") != "human":
        return None
    text = text_of(a.get("prompt")) or "(a message without text, such as a picture)"
    return {"id": str(a.get("source_uuid") or record.get("uuid") or text), "text": text}


def step(waiting: dict | None, record: dict) -> dict | None:
    """Follow one transcript record; returns the message still waiting for an answer."""
    if record.get("isSidechain"):
        return waiting
    new = human_midturn(record)
    if new:
        return new
    message = record.get("message")
    if not isinstance(message, dict):
        return waiting
    content = message.get("content")
    if record.get("type") == "assistant" and text_of(content):
        return None
    if record.get("type") == "user" and not record.get("isMeta") and text_of(content):
        return None  # a new turn: its own reply is due anyway
    return waiting


def records(lines):
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def read_tail(transcript: str) -> bytes:
    with open(transcript, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - TAIL_BYTES))
        return f.read()


def has_call(transcript: str, call_id: str) -> bool:
    lines = (line for line in read_tail(transcript).split(b"\n") if call_id.encode() in line)
    for record in records(lines):
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list) and any(
                isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id") == call_id for b in content):
            return True
    return False


def wait_for_call(transcript: str, call_id: str) -> bool:
    """Wait until this call's own record is written; any text before it is then written too."""
    deadline = time.monotonic() + RECORD_WAIT_SECONDS
    seen = -1
    while True:
        size = os.path.getsize(transcript)
        if size != seen:
            seen = size
            if has_call(transcript, call_id):
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def waiting_message(transcript: str) -> dict | None:
    tail = read_tail(transcript)
    # Nothing before the first queued message can matter, so most calls parse no JSON at all.
    first = tail.find(b'"queued_command"')
    if first < 0:
        return None
    tail = tail[tail.rfind(b"\n", 0, first) + 1:]
    waiting = None
    for record in records(tail.split(b"\n")):  # not splitlines(): JSON may hold a raw U+2028
        waiting = step(waiting, record)
    return waiting


def state_dir() -> Path:
    return Path(os.environ.get("ANSWER_FIRST_STATE") or Path.home() / ".claude" / "state" / "answer-first")


def count_denial(session: str, message_id: str) -> int:
    """How many calls this message has refused, this one included."""
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    # One byte appended per denial, so parallel calls can't lose a count. The name is a digest:
    # the id falls back to William's words when a record has no uuid.
    name = hashlib.sha256(f"{session}\0{message_id}".encode()).hexdigest()[:24]
    with open(folder / name, "ab") as f:
        f.write(b"x")
        f.flush()
        count = f.tell()
    if count == 1:
        cutoff = time.time() - STATE_KEEP_DAYS * 86400
        for old in folder.iterdir():
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
    return count


def hook() -> int:
    if os.environ.get("ANSWER_FIRST", "").lower() == "off":
        return 0
    call = json.load(sys.stdin)
    session, transcript = call.get("session_id"), call.get("transcript_path")
    if not session or not transcript or call.get("agent_id") or call.get("tool_name") in ASKS_WILLIAM:
        return 0
    waiting = waiting_message(transcript)
    call_id, late = call.get("tool_use_id"), False
    if waiting and call_id:
        late = not wait_for_call(transcript, call_id)
        waiting = waiting_message(transcript)
    if not waiting or count_denial(session, waiting["id"]) > MAX_DENIALS:
        return 0
    quote = " ".join(waiting["text"].split())
    quote = quote[:300] + ("…" if len(quote) > 300 else "")
    print(f"answer-first: William wrote while you were working and hasn't had a reply: \"{quote}\" "
          "Write him a visible answer now, in a response with no tool call: text next to a tool call "
          "can be cut to a one-line summary, so he may not have seen it. If he is correcting you, say what "
          "you'll do differently and do that. If he said stop, stop."
          + (f" (This call was not in the transcript after {RECORD_WAIT_SECONDS} s, so a reply written "
             "just before it may have been missed.)" if late else ""), file=sys.stderr)
    return 2


def bench(days: float) -> int:
    """Replay: messages William sent mid-turn, and how many got a tool call before any text."""
    since = time.time() - days * 86400
    total = fired = 0
    for path in glob.glob(str(Path.home() / ".claude" / "projects" / "*" / "*.jsonl")):
        if os.path.getmtime(path) < since:
            continue
        waiting, counted = None, None
        with open(path, errors="replace") as f:
            for record in records(f):
                new = human_midturn(record)
                if new and not record.get("isSidechain"):
                    total += 1
                waiting = step(waiting, record)
                content = (record.get("message") or {}).get("content") if waiting else None
                if record.get("type") == "assistant" and isinstance(content, list) and any(
                        isinstance(b, dict) and b.get("type") == "tool_use"
                        and b.get("name") not in ASKS_WILLIAM for b in content):
                    if counted != waiting["id"]:
                        counted = waiting["id"]
                        fired += 1
                        print(f"{Path(path).stem[:8]}  {' '.join(waiting['text'].split())[:100]}")
    print(f"mid-turn messages from William: {total}, would have been held for an answer: {fired}")
    if not total:
        print("none seen: either he sent none, or Claude Code changed how it records them")
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--bench"]:
        sys.exit(bench(float(sys.argv[2]) if len(sys.argv) > 2 else 14))
    try:
        sys.exit(hook())
    except Exception:  # fail open: a broken guard must never lock a session out of its tools
        sys.exit(0)
