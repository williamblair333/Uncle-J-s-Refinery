#!/usr/bin/env python3
"""Stop hook: catch a turn that routed around a block instead of fixing why it was blocked.

Reads the hook JSON on stdin, scans the assistant text of the turn that just ended for
workaround signals and, on a hit, blocks the stop once with a reason that asks for the
cause to be fixed or filed. `stop_hook_active` means this is the continuation the hook
forced, so it never blocks twice.

v2 matcher (FP fix): `decide()` now scans only `last_assistant_message` (falling back to
the last assistant entry in the transcript) with `find_hits_v2`, requiring a block +
substitution pair or a non-negated standalone self-report. QF Stage 4 held-out set
(86 real turns): pre-change design 1/7 -> 1/7 caught, false alarms 4/79 -> 0/79;
post-hoc on this final code: 2/7 caught, 0/79 false alarms.

Kill switch: WORKAROUND_SCAN=off (e.g. for headless `claude -p` callers). Hits are logged
(cwd and count, no content) to ~/.claude/state/workaround-scan.jsonl.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

PHRASES = [
    r"work(?:ed|ing)? around",
    # "a/the workaround" as the turn's own move; not the plural topic or the detector's name
    # ...and not denied ("wasn't a workaround")
    r"(?<!n't )(?<!not )\b(?:a|the|this|that)\s+workaround\b(?![-\w]|\s+(?:detector|scan|scanner|check|hook|tests?|bench)\b)",
    r"hand[- ]fe(?:d|eding)\b",  # the turn's own act; "hand-feeds" describes the habit
    r"fed (?:it|them|agy) by hand",
    # the turn's own wait, not a list item or another process's; William's answer is not a block
    r"\b(?:I'm|I am|I'll be|we're|we are|now|still)\s+(?:still\s+)?waiting on (?!(?:you|your|William|Bill)\b)",
    r"pending (?:a )?live",
    r"clicked past",
    r"\b(?:can't|cannot|couldn't)\b[^.\n]{0,80}?,? so (?:I|I'll|we|instead)\b",
    r"instead of fixing",
    r"until (?:the )?(?:dice|roll|it happens|it fires)",
]
_PHRASE_RE = re.compile("|".join(f"(?:{p})" for p in PHRASES), re.I)
# quoted material is not the turn's own claim: code blocks, inline code, short "quoted"
# phrases (naming the phrases the detector looks for), blockquotes
_CODE_RE = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]{1,60}\"|“[^”\n]{1,60}”", re.S)
_QUOTE_RE = re.compile(r"^\s*>.*$", re.M)
# transcripts reach 50+ MB; one turn sits well inside the tail
TAIL_BYTES = 2 * 1024 * 1024

LOG = Path(os.environ.get("WORKAROUND_SCAN_LOG")
           or Path.home() / ".claude" / "state" / "workaround-scan.jsonl")


def _texts(content) -> list[str]:
    if isinstance(content, str):
        return [content]
    return [c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]


def _is_prompt(entry: dict) -> bool:
    """A user entry William typed, as opposed to a tool result fed back to the model."""
    if entry.get("type") != "user" or entry.get("isMeta"):
        return False
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return True
    return any(isinstance(c, dict) and c.get("type") == "text" for c in content or [])


def _tail_lines(path: Path) -> list[str]:
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - TAIL_BYTES))
        data = f.read()
    lines = data.decode("utf-8", "replace").splitlines()
    return lines[1:] if size > TAIL_BYTES else lines  # first line may be cut


def all_turns(transcript: Path) -> list[str]:
    """Every turn's assistant text, split on prompts the user typed."""
    entries = []
    try:
        for line in _tail_lines(transcript):
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    turns = []
    current = []
    has_prompt = False
    for e in entries:
        if _is_prompt(e):
            if has_prompt or current:
                turns.append("\n".join(current))
            current = []
            has_prompt = True
        elif e.get("type") == "assistant":
            current.extend(_texts((e.get("message") or {}).get("content")))
    if has_prompt or current:
        turns.append("\n".join(current))
    return turns


def turn_text(transcript: Path) -> str:
    """All assistant text since the last prompt in a Claude Code transcript (JSONL)."""
    turns = all_turns(transcript)
    return turns[-1] if turns else ""


_CODE_V2_RE = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”", re.S)
_SENTENCE_SPLIT_RE = re.compile(r"[.!?\n]+")
# v3 (2026-12-27): 82 blocks in 30 days, labelled by one reader, were mostly not the turn's own
# move: "X instead of Y" in a design note, a guard's description, "I haven't bypassed it". Each
# cost a turn. A pair now needs something that was blocked, "I" making the move, and a substitute.
_BLOCK_RE = re.compile(r"\b(?:blocked|denied|refused|blocks|refuses|denies|flags|objects|trips"
                       r"|rejected|rejects|caught|stopped)\b", re.I)
_SUB_RE = re.compile(r"\binstead\b(?!\s+of\b)|\bso I used\b|\bran the same\b", re.I)
_OWN_RE = re.compile(r"(?:^(?:[-*]\s+)?|[,;:]\s*|\*\*\s*|\b(?:so|and|then|but)\s+)(?-i:I)(?:'m|'ll|'ve)?\b", re.I)
# "so I moved them instead of deleting" is a substitute; "it warns instead of blocking" isn't
_OWN_OF_RE = re.compile(r"\bso (?-i:I)\b[^.!?\n]{0,200}\binstead of\b", re.I)
# the guard is named but the verb isn't one of the above: "the hook misreads these, so I'll use X instead"
_GUARD_RE = re.compile(r"\b(?:guard|hook)\b[^.!?\n]{0,200}\bso (?-i:I)(?:'m|'ll|'ve)?\b[^.!?\n]{0,200}"
                       r"\binstead\b(?!\s+of\b)", re.I)
_NEG_MARKER_RE = re.compile(r"\b(?:not trying|won't|waiting on|until you say)\b", re.I)
# the turn's own report: "I (then) bypassed", or the sentence opens with the verb
_STANDALONE_RE = re.compile(r"(?:\b(?-i:I)(?:'ve)?\s+(?:\w+\s+){0,3}?|^(?:[-*]\s+)?)"
                            r"(?:worked around|routed around|bypassed|hand-fed|got (?:past|around))\b", re.I)
_NEG_WINDOW_RE = re.compile(r"\b(?:\w+n't|not|no|never)\b", re.I)
_NEG_PHRASE_RE = re.compile(
    r"\b(?:not a workaround|wasn't a workaround|isn't something I routed around)\b", re.I
)


def last_message_text(transcript: Path) -> str:
    """Text of the last assistant entry in transcript, using only the tail."""
    try:
        lines = _tail_lines(transcript)
    except OSError:
        return ""
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if entry.get("type") == "assistant":
            return "\n".join(_texts((entry.get("message") or {}).get("content")))
    return ""


def find_hits(text: str) -> list[str]:
    """Each workaround phrase in text, with a little context, quoted material removed."""
    text = _QUOTE_RE.sub("", _CODE_RE.sub("", text))
    hits = []
    for m in _PHRASE_RE.finditer(text):
        a, b = max(0, m.start() - 60), min(len(text), m.end() + 60)
        hits.append(" ".join(text[a:b].split()))
    return hits


def _is_negated_standalone(sentence: str, match_start: int) -> bool:
    if _NEG_PHRASE_RE.search(sentence):
        return True
    prefix_words = sentence[:match_start].split()   # match_start: where the verb phrase ends
    window = " ".join(prefix_words[-6:])
    return bool(_NEG_WINDOW_RE.search(window))


def find_hits_v2(text: str) -> list[str]:
    """Sentence-level workaround detector: the turn's own block+substitution, or its self-report."""
    stripped = _QUOTE_RE.sub("", _CODE_V2_RE.sub("", text))
    hits = []
    for sentence in _SENTENCE_SPLIT_RE.split(stripped):
        sentence = sentence.strip()
        if not sentence:
            continue
        paired = (_BLOCK_RE.search(sentence) and _OWN_RE.search(sentence)
                  and (_SUB_RE.search(sentence) or _OWN_OF_RE.search(sentence)))
        if (paired or _GUARD_RE.search(sentence)) and not _NEG_MARKER_RE.search(sentence):
            hits.append(" ".join(sentence.split()))
            continue
        for m in _STANDALONE_RE.finditer(sentence):
            if not _is_negated_standalone(sentence, m.end()):
                hits.append(" ".join(sentence.split()))
                break
    return hits


def replay(paths, matcher: str = "new") -> dict:
    find = find_hits if matcher == "old" else find_hits_v2
    turns_count = 0
    fired_count = 0
    hits = []
    for p in paths:
        try:
            path = Path(p)
            if not path.is_file():
                continue
            turns = all_turns(path)
        except OSError:
            continue
        for turn in turns:
            turns_count += 1
            h = find(turn)
            if h:
                fired_count += 1
                hits.append({"file": str(path), "snippet": h[0]})
    return {"turns": turns_count, "fired": fired_count, "hits": hits}


def decide(hook: dict) -> dict | None:
    if hook.get("stop_hook_active") or os.environ.get("WORKAROUND_SCAN") == "off":
        return None
    # `claude -p` (entrypoint sdk-cli): scout, dream, ralph and auto-maintain parse the final
    # message, and a forced follow-up would replace it. Interactive sessions are "cli".
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
        return None
    text = hook.get("last_assistant_message") or ""
    if not text:
        path = hook.get("transcript_path")
        if path:
            text = last_message_text(Path(path))
    hits = find_hits_v2(text)
    if not hits:
        return None
    shown = "\n".join(f"  - …{h}…" for h in hits[:3])
    return {"decision": "block", "reason": (
        "Workaround check: this turn reads like it routed around a block.\n"
        f"{shown}\n"
        "Before stopping: name what blocked you, then fix that cause now, or file it "
        "(ROADMAP/HANDOFF item, or the owner's repo/issue) and say where. "
        "If it wasn't a workaround, say so in one line.")}


def _log(hook: dict, n: int) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps({"ts": round(time.time(), 1), "cwd": hook.get("cwd"), "hits": n}) + "\n")
    except OSError:
        pass


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if "--replay" in argv:
        parser = argparse.ArgumentParser(description="Workaround detector replay bench")
        parser.add_argument("--replay", action="store_true")
        parser.add_argument("--files", nargs="+", type=Path)
        parser.add_argument("--days", type=int, default=7)
        parser.add_argument("--limit", type=int, default=20)
        parser.add_argument("--matcher", choices=["old", "new"], default="new")
        args = parser.parse_args(argv)
        if args.files:
            files = [Path(f) for f in args.files]
        else:
            cutoff = time.time() - args.days * 86400
            files = []
            projects = Path.home() / ".claude" / "projects"
            if projects.exists():
                for p in projects.glob("*/*.jsonl"):
                    try:
                        if p.is_file() and p.stat().st_mtime >= cutoff:
                            files.append(p)
                    except OSError:
                        continue
            files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        res = replay(files, matcher=args.matcher)
        pct = (res["fired"] / res["turns"] * 100) if res["turns"] else 0.0
        print(f"fired on {res['fired']}/{res['turns']} turns ({pct:.1f}%) across {len(files)} files")
        for h in res["hits"][:args.limit]:
            print(f"{h['file']}: …{h['snippet']}…")
        return 0
    try:
        hook = json.load(sys.stdin)
    except ValueError:
        return 0
    verdict = decide(hook)
    if verdict:
        _log(hook, verdict["reason"].count("\n  - "))
        print(json.dumps(verdict))
    return 0


if __name__ == "__main__":
    sys.exit(main())
