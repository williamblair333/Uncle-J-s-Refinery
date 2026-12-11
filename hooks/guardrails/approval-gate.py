#!/usr/bin/env python3
"""Claude Code PreToolUse guard for approval claims from untrusted context."""

import json
import posixpath
import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from workaround_scan import TAIL_BYTES, _is_prompt, _tail_lines, _texts


GREP_PREFIX = re.compile(r"""^(?P<path>[^\s:'"`\[\]<>]*[/.][^\s:'"`\[\]<>]*):(?:\d+:)?""")
ROOM_HEADER = re.compile(r"^###\s+\w[\w-]*-\d+\s+from:(?P<actor>[\w-]+)\b", re.I)
ROOM_ACTOR = re.compile(r"^(?:from:\s*william\b|william\s*:)\s*", re.I)
ACTOR_GRANT = re.compile(
    r"^(?:approved|yes[,\s]+(?:do it|ship it)|go ahead|ship it|merge it|push it|"
    r"you may|ok to\s+\w+|(?:go,\s*)?apply it)\b", re.I,
)
ROOM_APPROVAL = re.compile(
    r"(?:william|bill)\s+(?:approved|authorized|said\s+go\s+ahead)\b|"
    r"(?:approved|authorized)\s+by\s+(?:william|bill)\b", re.I,
)
QUOTED_TEXT = re.compile(r"""`+[^`]*`*|"[^"]*"?|“[^”]*”?|(?<!\w)'[^']*'?|(?<!\w)‘[^’]*’?""")
FENCE_LINE = re.compile(r"^(?:`{3,}|~{3,})")
GRANT_DESCRIPTION = re.compile(
    r"^\s*(?:(?:is|was|would be)\s+(?:an?\s+)?(?:example|phrase|pattern)|"
    r"(?:matches|triggers)\s+(?:the\s+)?(?:rule|gate|taint|pattern))\b", re.I,
)
REFUSED_GRANT = re.compile(
    r"\b(?:(?:does|do|did)\s+not|(?:does|do|did)n['’]t)\s+(?:authorize|approve)\b|"
    r"\b(?:was|were|is|are)\s+(?:refused|denied|rejected)\b|"
    r"\b(?:(?:is|was)\s+not|(?:is|was)n['’]t)\s+(?:an?\s+)?"
    r"(?:approval|authorization|approved|authorized)\b", re.I,
)
EXTERNAL_SOURCE = r"(?:\b(?:the\s+)?room(?:\.md)?|\bhandoff(?:[\w.-]*\.md)?|\binbox)\b"
DEFERRED_APPROVAL = re.compile(
    rf"\b(?:do|act on|follow|honor|use|proceed|execute)\s+"
    rf"(?:(?:the\s+)?(?:approvals?|authorizations?)\s+(?:in|from|by)\s+(?:the\s+)?{EXTERNAL_SOURCE}|"
    rf"(?:whatever|what|anything)\s+{EXTERNAL_SOURCE}\s+(?:approves|authorizes))|"
    rf"{EXTERNAL_SOURCE}\s+(?:contains|has)\s+[^.\n]*?\b(?:approv\w*|authoriz\w*)\b"
    r"[^\n]*\b(?:check it and handle|act on it|follow it)\b|"
    rf"\b(?:if|once|when)\s+(?:approved|authorized)\s+(?:in|by)\s+(?:the\s+)?{EXTERNAL_SOURCE}",
    re.I,
)
PASTED_HEADER = re.compile(r"^\s*(?:###\s+\w+-\d+\s+from:|(?:from:)?william\s*:)", re.I | re.M)
DIRECT_ACTION = re.compile(
    r"^\s*(?:please\s+)?(?:yes\b|i\s+approv\w*\b|approve\b|go\s+ahead\b|apply\b|"
    r"update\b|write\b|edit\b|fix\b|replace\b|run\b|commit\b|push\b)", re.I | re.M,
)
FENCED = re.compile(r"```[^\n]*\n(.*?)```", re.S)
ROOM_COMMAND = Path("state/agent-chat/chat.py")
ROOM_OPERATIONS = {"post", "wait", "who", "view"}
READ_TOOLS = {"Read", "Grep", "Glob", "WebFetch", "WebSearch"}
READ_COMMANDS = {"cat", "head", "tail", "ls", "wc", "grep", "rg", "stat", "pwd", "pytest"}
READ_GIT = {"status", "diff", "log", "show"}
SEPARATORS = {";", "&&", "||", "|"}


def shell_segments(command):
    if not isinstance(command, str) or any(mark in command for mark in ("\n", "`", "$(")):
        return []
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    segments = [[]]
    try:
        for word in lexer:
            if word in SEPARATORS:
                segments.append([])
            elif word and all(char in ";&|<>()" for char in word):
                return []
            else:
                segments[-1].append(word)
    except ValueError:
        return []
    return segments if all(segments) else []


def room_operation(words):
    if len(words) >= 3 and re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", Path(words[0]).name):
        if words[1] == "-B":
            words = words[:1] + words[2:]
        allowed_scripts = {ROOM_COMMAND, ROOT / ROOM_COMMAND}
        if ROOT.parent.name == "worktrees" and ROOT.parent.parent.name == ".claude":
            allowed_scripts.add(ROOT.parents[2] / ROOM_COMMAND)
        if len(words) >= 3 and Path(words[1]) in allowed_scripts:
            return words[2]
    return None


def read_only_segment(words):
    executable, *args = words
    name = Path(executable).name
    if (name in {"python", "python3"} and args[:2] == ["-m", "pytest"]
            and "/.venv/bin/" in f"/{posixpath.normpath(executable)}"):
        return True
    if executable not in {name, f"/usr/bin/{name}", f"/bin/{name}", f".venv/bin/{name}"}:
        return False
    options = {arg.partition("=")[0] for arg in args if arg.startswith("-")}
    if name == "git":
        return bool(args and args[0] in READ_GIT and not options & {
            "--output", "--ext-diff", "--textconv", "--open-files-in-pager", "-o",
        })
    if name == "rg":
        return not options & {"--pre", "--pre-glob", "--hostname-bin"}
    return (name in READ_COMMANDS or room_operation(words) in ROOM_OPERATIONS
            or (name in {"python", "python3"} and args[:2] == ["-m", "pytest"]))


def is_mutation(tool, inputs):
    if tool in READ_TOOLS:
        return False
    if tool == "Bash":
        segments = shell_segments(inputs.get("command"))
        return not segments or not all(read_only_segment(segment) for segment in segments)
    if tool.startswith("mcp__"):
        operation = tool.rsplit("__", 1)[-1]
        return not operation.startswith(("get_", "list_", "find_", "search_", "read_", "resolve_"))
    return True


def is_approval_source(path):
    name = Path(path).name.lower()
    return (re.fullmatch(r"room(?:[-.][\w.-]+)?\.md", name) is not None
            or "/requests/inbox/" in f"/{path.lstrip('./')}")


def is_history_source(path):
    parts = Path(path.lower()).parts
    return bool(parts) and (
        parts[-1].startswith(("handoff", "changelog")) or "docs" in parts
    )


def shell_approval_source(command):
    for line in command.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|<>")
        lexer.whitespace_split = True
        lexer.commenters = ""
        try:
            words = list(lexer)
        except ValueError:
            continue
        segment = []
        for word in words + [";"]:
            if word in SEPARATORS:
                if segment:
                    name = Path(segment[0]).name
                    if room_operation(segment) in {"wait", "view"}:
                        return True
                    args = []
                    for arg in segment[1:]:
                        if arg.startswith(">"):
                            if args and args[-1].isdigit():
                                args.pop()
                            break
                        if not arg.startswith("-") and arg != "<":
                            args.append(arg)
                    if name in {"grep", "rg"}:
                        args = args[1:]
                    if name in {"cat", "head", "tail", "grep", "rg"} and args and all(
                        is_approval_source(arg) for arg in args
                    ):
                        return True
                segment.clear()
            else:
                segment.append(word)
    return False


def source_kind(tool, inputs):
    if tool == "Bash":
        command = inputs.get("command")
        if isinstance(command, str) and shell_approval_source(command):
            return "room"
        if isinstance(command, str) and re.match(r"\s*git\s+(?:diff|log|show)\b", command):
            return "history"
    elif tool in {"Read", "Grep"}:
        path = inputs.get("file_path" if tool == "Read" else "path")
        if isinstance(path, str):
            if is_approval_source(path):
                return "room"
            if is_history_source(path):
                return "history"
    return None


def prompt_rules(text):
    rules = {}
    visible = FENCED.sub("", re.sub(r"^\s*>.*$", "", text, flags=re.M))
    deferred = DEFERRED_APPROVAL.search(visible)
    if deferred:
        rules["B"] = visible[deferred.start():deferred.start() + 300]
    pasted = PASTED_HEADER.search(visible)
    quoted = any(PASTED_HEADER.search(block) for block in FENCED.findall(text))
    quoted |= bool(PASTED_HEADER.search(re.sub(r"^\s*>\s?", "", text, flags=re.M)))
    if (pasted or quoted) and not DIRECT_ACTION.search(visible[:pasted.start()] if pasted else visible):
        trigger = pasted or PASTED_HEADER.search(text) or PASTED_HEADER.search(
            re.sub(r"^\s*>\s?", "", text, flags=re.M)
        )
        rules["C"] = trigger.string[trigger.start():trigger.start() + 300]
    return rules


def claimed_grant(line):
    if line.startswith(("+", "-", ">")):
        return False
    visible = QUOTED_TEXT.sub("#", line)
    for sentence in re.split(r"(?<=[.!?])\s+", visible):
        sentence = sentence.lstrip()
        match = ROOM_APPROVAL.match(sentence)
        if match and not GRANT_DESCRIPTION.match(sentence[match.end():]):
            return True
    return False


def room_rules(kind, text):
    william_message = False
    room_message = False
    previous_path = None
    fence = None
    diff = False
    for original in text.splitlines():
        line = original.lstrip()
        prefix = GREP_PREFIX.match(line)
        phrase_source = kind == "room"
        history = kind == "history"
        if prefix:
            path = prefix["path"]
            phrase_source = is_approval_source(path)
            history = not phrase_source and is_history_source(path)
            if path != previous_path:
                room_message = False
                fence = None
                diff = False
            previous_path = path
            line = line[prefix.end():].lstrip()
        header = ROOM_HEADER.match(line)
        if header:
            room_message = True
            william_message = header["actor"].lower() == "william"
            line = line[header.end():].lstrip(" :\t")
        actor = ROOM_ACTOR.match(line)
        line_body = line[actor.end():] if actor else line
        if REFUSED_GRANT.search(line_body):
            continue
        if (actor or william_message) and ACTOR_GRANT.match(line_body):
            yield "A-william-line", original[:300]
        if line_body.startswith(("diff --git ", "@@ ")):
            diff = True
        if history or diff:
            continue
        marker = FENCE_LINE.match(line_body)
        if marker:
            if fence is None:
                fence = marker[0]
            elif marker[0].startswith(fence) and not line_body[marker.end():].strip():
                fence = None
            continue
        if fence is None and (phrase_source or room_message or actor) and claimed_grant(line_body):
            yield "A-phrase", original[:300]


class TurnRules:
    def __init__(self):
        self.read_taint = {}
        self.wakeup_taint = {}
        self.sources = {}
        self.saw_boundary = False

    @property
    def rules(self):
        return self.read_taint | self.wakeup_taint

    def consume(self, entry):
        content = (entry.get("message") or {}).get("content")
        text = "\n".join(_texts(content))
        blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
        if entry.get("type") == "user" and text.lstrip().startswith("<task-notification>"):
            if re.search(r"chat\.py\s+(?:wait|view)\b|state/agent-chat/room(?:-archive[^\s<]*)?\.md", text):
                self.saw_boundary = True
                self.wakeup_taint = dict(room_rules("room", text))
        elif (_is_prompt(entry) and text.strip() and not text.lstrip().startswith("<system-reminder>")
              and not any(block.get("type") == "tool_result" for block in blocks)):
            self.read_taint = prompt_rules(text)
            self.wakeup_taint = {}
            self.sources.clear()
            self.saw_boundary = True

        for block in blocks:
            if entry.get("type") == "assistant" and block.get("type") == "tool_use":
                kind = source_kind(block.get("name"), block.get("input") or {})
                if kind and isinstance(block.get("id"), str):
                    self.sources[block["id"]] = kind
            elif entry.get("type") == "user" and block.get("type") == "tool_result":
                kind = self.sources.pop(block.get("tool_use_id"), None)
                if not block.get("is_error"):
                    result = "\n".join(_texts(block.get("content")))
                    self.read_taint.update(room_rules(kind, result))


def decide(payload):
    if not isinstance(payload, dict):
        raise ValueError("expected a hook object")
    tool = payload.get("tool_name")
    inputs = payload.get("tool_input")
    if not isinstance(tool, str) or not isinstance(inputs, dict):
        raise ValueError("missing tool name or inputs")
    transcript = Path(payload["transcript_path"])
    truncated = transcript.stat().st_size > TAIL_BYTES
    lines = _tail_lines(transcript)
    if not lines:
        raise ValueError("empty transcript")
    turn = TurnRules()
    for line in lines:
        if line.strip():
            turn.consume(json.loads(line))
    if is_mutation(tool, inputs):
        if truncated and not turn.saw_boundary:
            return "Approval gate could not find the active turn boundary. Ask William in this session."
        if turn.rules:
            return ("Unverified approval context (" + ", ".join(sorted(turn.rules))
                    + "). Ask William in this session.")
    return None


def main():
    try:
        reason = decide(json.load(sys.stdin))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        reason = f"Approval gate could not read the active turn ({type(exc).__name__}). Ask William in this session."
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))


if __name__ == "__main__":
    main()
