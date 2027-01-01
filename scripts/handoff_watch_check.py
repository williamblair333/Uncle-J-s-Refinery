#!/usr/bin/env python3
"""Stop once when a run file that logs to william-run.log is handed over with no watch armed.

The manager hands William `bash ~/<file>` scripts whose output lands in william-run.log, and
must be watching that log (a Monitor, or a background Bash wait) when it does, or a failed run
goes unnoticed until William asks. A memory note failed three times (2026-12-16), so this
checks it: the final message names such a file in code, and no watch on the log was started
since William's last message -> block once with the fix.
"""

from datetime import datetime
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
_RAW_SUDO = re.compile(r"^\s*(?:!\s*)?sudo\s+")
# "paste it here" doesn't count when it is quoted, or offered instead of a file path (a document, not output).
_OUTPUT_ASK = re.compile(
    r"\b(?:send me the output|(?<![\"\u201c])(?<!path or )paste it here|"
    r"(?:paste (?:what it prints|the output)|and paste (?:it|the result|what (?:it|you) (?:see|get)))"
    r"(?! (?:back )?(?:at|into|in (?:the |a )?(?:prompt|terminal|script))\b))\b",
    re.IGNORECASE,
)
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


# q122: how a watch's task id reaches the transcript, and how its end does.
_STARTED_ID = re.compile(r"Monitor started \(task ([A-Za-z0-9_-]+)|running in background with ID: ([A-Za-z0-9_-]+)")
# One segment per notification: its id, then everything up to the next id, so two notifications in one entry
# never lend each other an end marker.
_NOTICE = re.compile(r"<task-id>([A-Za-z0-9_-]+)</task-id>(.*?)(?=<task-id>|\Z)", re.DOTALL)
_ENDED = re.compile(r"<status>(?:completed|failed|killed|stopped|cancelled|canceled|timed[_ ]?out)</status>"
                    r"|\[Monitor expired|Monitor stopped")


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, dict):
            inner = block.get("text") if block.get("type") == "text" else block.get("content")
            parts.append(_content_text(inner) if inner is not None else "")
    return "\n".join(parts)


def _seconds(entry: dict) -> float | None:
    try:
        return datetime.fromisoformat(str(entry.get("timestamp")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _still_in_time(entry: dict, timeout_ms, now: float | None) -> bool:
    """A Monitor's own deadline (5 minutes unless set, 30 at most) hasn't passed. Unknown times count as passed."""
    start = _seconds(entry)
    if start is None or now is None:
        return False
    limit = timeout_ms if isinstance(timeout_ms, (int, float)) else 300_000
    return 0 <= now - start < min(limit, 1_800_000) / 1000


def _watch_armed(entries: list[dict], wanted=lambda text: LOG_NAME in text) -> bool:
    """A live Monitor or background Bash whose input `wanted` accepts (default: names the log), started after
    William's last message. A Monitor from before it counts too while its own deadline hasn't passed: heartbeat
    prompts look like his messages, and most stops of 12-16 to 12-26 came while a watch was running.

    Live (q122, 12-16 15:4x): no later notification ends its task (Monitor expired, a <status> of completed/failed/
    killed/stopped, or a TaskStop on its id). A watch whose task id can't be read still counts, as before."""
    last = max((i for i, e in enumerate(entries) if _is_williams_message(e)), default=-1)
    watches: list[dict] = []
    ended: set[str] = set()
    now = next((s for e in reversed(entries) if (s := _seconds(e)) is not None), None)
    for index, entry in enumerate(entries):
        content = (entry.get("message") or {}).get("content")
        if entry.get("type") == "assistant":
            for block in content or []:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                inp = block.get("input") or {}
                if block.get("name") == "TaskStop":
                    ended.add(str(inp.get("task_id") or inp.get("shell_id") or ""))
                    continue
                watch = block.get("name") == "Monitor" or (
                    block.get("name") == "Bash" and inp.get("run_in_background") is True)
                early = index <= last
                if early and not (block.get("name") == "Monitor" and _still_in_time(entry, inp.get("timeout_ms"), now)):
                    continue
                if watch and wanted(json.dumps(inp)):
                    watches.append({"use": block.get("id"), "task": None, "early": early})
            continue
        if entry.get("type") == "user":
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    found = _STARTED_ID.search(_content_text(block.get("content")))
                    pending = [w for w in watches if w["use"] == block.get("tool_use_id") and w["task"] is None]
                    if found and pending:
                        pending[-1]["task"] = found.group(1) or found.group(2)
        # Notifications reach the real transcript as queue-operation (content) and attachment (prompt) entries,
        # not only as user messages (12-16 transcript); read all three.
        attachment = entry.get("attachment") if isinstance(entry.get("attachment"), dict) else {}
        text = "\n".join(t for t in (_content_text(content), _content_text(entry.get("content")),
                                     _content_text(attachment.get("prompt"))) if t)
        for task, body in _NOTICE.findall(text):
            if _ENDED.search(body):
                ended.add(task)
    return any(not w["early"] if w["task"] is None else w["task"] not in ended for w in watches)


# A Gitea web approval handed to William (12-18: #796, #804, #809) must also hand him what merges it, or he has to
# come back and say "done" (14:31 miss). Since X3 no stored credential can lift protection and approval-watch is
# retired (rc 10): a protected-path ask carries the one command `bash ~/qfbg <owner>/<repo> <N> --head <sha>` (his own
# login); a critical-tier ask needs nothing more, because the merge bot merges after his Approve. The ask: a
# .../pulls/<N> link plus the verb "approve" ("approved"/"approval" alone is a report, not an ask).
_PULL_LINK = re.compile(r"https?://[^\s)`>\"'\]]+/pulls/(\d+)")
_APPROVE = re.compile(r"\bapprove\b", re.IGNORECASE)
_CRITICAL = re.compile(r"critical[- ]tier|tier[ :]+critical", re.IGNORECASE)

# The same promise in other words. "can't merge by itself" and "the merge bot can never merge it" don't match.
# `(?<!ever )` covers both "never merge" and "not ever merge".
_BOT_MERGES = re.compile(
    r"\bmerge bot\s+(?:then\s+|will\s+)?(?:does the rest|merges?)\b"
    r"|(?<!not )(?<!n't )(?<!n’t )(?<!ever )\bmerges?\s+(?:by\s+(?:itself|themselves)|on\s+(?:its|their)\s+own|automatically)\b",
    re.IGNORECASE)


def _approval_asks(text: str) -> list[str]:
    """PR numbers whose link sits in, or next to, a paragraph that says "approve" (the 12-18 asks put the verb on
    the line before a fenced link, or in the paragraph after it)."""
    paragraphs = re.split(r"\n[ \t]*\n", text)
    found = set()
    for i, paragraph in enumerate(paragraphs):
        links = _PULL_LINK.findall(paragraph)
        if links and any(_APPROVE.search(p) for p in paragraphs[max(i - 1, 0):i + 2]):
            found.update(links)
    return sorted(found, key=int)


def _qfbg_given(text: str, number: str) -> bool:
    """The exact qfbg line for this PR, pinned to a full head sha."""
    return bool(re.search(rf"~/qfbg\s+[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\s+{number}\s+--head\s+[0-9a-f]{{40}}(?![0-9a-f])",
                          text))


def _bot_merges(text: str, number: str) -> bool:
    """The reply says the merge bot merges this PR. A paragraph that names only other PRs says nothing about it.

    "#2" is mostly an item of a list, so a number below 100 is a PR only when the reply links that PR."""
    linked = set(_PULL_LINK.findall(text))
    for paragraph in re.split(r"\n[ \t]*\n", text):
        if _CRITICAL.search(paragraph) or _BOT_MERGES.search(paragraph):
            named = [n for n in re.findall(r"(?:#|\bPR\s+|/pulls/)(\d+)", paragraph) if n in linked or len(n) > 2]
            if not named or number in named:
                return True
    return False


def _unwatched_approvals(text: str, entries: list[dict]) -> list[str]:
    return [n for n in _approval_asks(text) if not _qfbg_given(text, n) and not _bot_merges(text, n)]


# PR mechanics handed to William (open, click merge, rebase): sessions open and merge their own PRs with gitea_pr.py
# (William 12-18). Only a protected-path web approval, a critical-tier "approve N" or the no-ci list may reach him.
# Phrases benched 12-17 over 38,131 assistant texts (mafski e42e7e14:868, me 55e16a6b:789/805/824/1065/1105/1133 fire).
_PR_WORDS = r"(?:pr\b|prs\b|pull request)"
_PR_HANDOFF = [re.compile(p, re.IGNORECASE) for p in (
    r"\b(?:click|press)\s+(?:\*\*|`|\")?(?:merge(?!\s+conflict)|create pull request|new pull request)\b",
    r"(?:pull request|/pulls/|/compare/)[^\n]{0,160}\b(?:click|press)\s+(?:\*\*|`|\")?create\b",
    r"\b(?:click|press)\s+(?:\*\*|`|\")?create\b[^\n]{0,80}(?:pull request|/pulls/)",
    r"\b(?:ready|waiting|left|wait)\s+for\s+(?:you|william)\s+to\s+(?:review\s+and\s+)?(?:open|merge|create|rebase)\b",
    r"\bwaiting\s+(?:for|on)\s+(?:your|william'?s)\s+(?:go|ok|okay|word)\b[^.\n]{0,40}\b(?:merge|open)\b",
    r"\b(?:you|william)\s+(?:can|could|need to|needs to|should|will need to|have to|has to|must)\s+"
    r"(?:open|merge|create|rebase)\b[^.\n]{0,40}" + _PR_WORDS,
    r"\b(?:please|could you|can you|would you)\b[^.\n]{0,30}\b(?:open|merge|create|rebase)\b[^.\n]{0,40}" + _PR_WORDS,
    r"\bI\s+(?:can'?t|cannot|can not|am unable to|'m unable to)\s+(?:open|merge|create)\b[^.\n]{0,40}" + _PR_WORDS,
    r"\b(?:two|three|\d)\s+ways\s+to\s+(?:open|merge)\b",
    r"\bto\s+(?:open|merge)\s+(?:it|the pr|the pull request)\s+(?:yourself|in the browser|on gitea)\b",
)]
_PR_ALLOWED = re.compile(
    r"protected[- ](?:path|file|branch)|\.gitea/workflows|break[- ]glass|critical[- ]tier|"
    r"tier[ :]+critical|\bno-ci\b|gitea-no-ci-repos|\bapprove\s+#?\d+\b", re.IGNORECASE)
_RUN_THIS = re.compile(r"\b(?:run|paste)\s+(?:these|this|the following|it)\b|\byour own terminal\b", re.IGNORECASE)
_PR_API = re.compile(r"/api/v1/repos/\S*/pulls\b|\"Do\"\s*:\s*\"merge\"|gitea_pr\.py\s+(?:open|merge)", re.IGNORECASE)


# "Don't click merge: the merge bot does it" tells William NOT to (12-29, a false block). The negation must stand
# directly before the verb, so "Don't rebase, click Merge" still blocks.
_NEGATED = re.compile(r"\b(?:(?:don['’]t|do not|not|never)(?: (?:need|have) to)?|no need to) $", re.IGNORECASE)


def _pr_handoff(text: str) -> str | None:
    """The phrase that hands William PR mechanics without an allowed reason, else None."""
    if not text or _PR_ALLOWED.search(text):
        return None
    for pattern in _PR_HANDOFF:
        for match in pattern.finditer(text):
            if not _NEGATED.search(text[max(match.start() - 40, 0):match.start()]):
                return match.group(0)
    run, api = _RUN_THIS.search(text), _PR_API.search(text)
    if run and api:
        return f"{run.group(0)} ... {api.group(0)}"
    return None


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
        if files and _watch_armed(entries):
            files = []
        prs = _unwatched_approvals(text, entries)
        check_handoff = os.environ.get("PR_HANDOFF_CHECK") != "off"
        mechanics = _pr_handoff(text) if check_handoff else None
        manual_output = check_handoff and (
            bool(_OUTPUT_ASK.search(" ".join(text.split())))
            or any(_RAW_SUDO.match(line) for line in _code_spans(text))
        )
        if not files and not prs and not mechanics and not manual_output:
            return None
        _log(hook, files=files, prs=prs, pr_handoff=mechanics, manual_output=manual_output)
        return {"decision": "block", "reason": "\n".join(
            [f"{name} writes {LOG_NAME}: arm a Monitor on {LOG_NAME} for its === marker "
             "before handing it over." for name in files]
            + [f"PR {n}: you asked William for a web approval without what merges it. Give him the one command "
               f"`bash ~/qfbg <owner>/<repo> {n} --head <the 40-hex sha he approves>` in the same message (his own "
               "login; approval-watch is retired since X3), or say it is critical-tier (the merge bot merges after "
               "his Approve)." for n in prs]
            + ([f"\"{mechanics}\": hand the branch over yourself with "
                "`python3 $STACK_ROOT/scripts/agit_handoff.py --title T --body-file F` as bill on dma64 "
                "(elsewhere `python3 $STACK_ROOT/scripts/gitea_pr.py open --repo bill/<repo>`); "
                "the merge bot merges governed repos. Ask William only for a protected-path "
                "web Approve plus `bash ~/qfbg <owner>/<repo> <N> --head <sha>`, or a critical-tier Approve; never "
                "to open, click merge or rebase."] if mechanics else [])
            + (["Don't hand William a raw sudo command or ask him to paste output: get it yourself "
                "(agent worker, DB, logs), or wrap it in a ~/qf* script that writes === markers "
                "to william-run.log and arm a Monitor on that log."] if manual_output else []))}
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
