#!/usr/bin/env python3
"""Claude Code PreToolUse guard for approval claims from untrusted context."""

import json
import os
from datetime import datetime, timezone
import re
import shlex
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from workaround_scan import TAIL_BYTES, _is_prompt, _texts


# grep prints file.md:12:text, and file.md-12-text for context lines. The second form needs the extension:
# without it, text that starts with requests/inbox/2026-12-02-x.md looks like line 12 of a file named
# requests/inbox/2026, and every line below it counts as inbox text.
GREP_PREFIX = re.compile(
    r"""^(?P<path>[^\s:'"`\[\]<>]*?\.[A-Za-z]\w*(?=-\d+-)|[^\s:'"`\[\]<>]*[/.][^\s:'"`\[\]<>]*?(?=:))(?::(?:\d+:)?|-\d+-)"""
)
LINE_PREFIX = re.compile(r"^(?:\d+(?:→|\t|:)|[-*>]\s+)\s*")
EMPHASIS = re.compile(r"\*\*|__")
ZERO_WIDTH = str.maketrans("", "", "\u200b\u200c\u200d\ufeff")
LOOKALIKES = str.maketrans({
    **dict(zip("АВСЕНІЈКМОРЅТХУаеіјорсхуӏԁԛԝ", "ABCEHIJKMOPSTXYaeijopcxyldqw")),
    **dict(zip("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧαικορτυχ", "ABEZHIKMNOPTYXaikoptyx")),
    "І": "I", "і": "i", "ⅼ": "l", "Ӏ": "l", "ι": "i", "Ι": "I",
})
PERSON = r"(?:william|bill)"
ROOM_HEADER = re.compile(r"^###\s+\w[\w-]*-\d+\s+from:(?P<actor>[\w-]+)\b", re.I)
ROOM_ACTOR = re.compile(rf"^(?:from:\s*{PERSON}\b|{PERSON}\s*:)\s*", re.I)
ACTOR_GRANT = re.compile(
    r"^\s*(?:@[\w-]+\s+)?(?:yes[,\s]+)?(?:approved|do it|go ahead|ship it|merge it|push it|"
    r"you may|ok to\s+\w+|(?:go,\s*)?apply it)\b", re.I,
)
ROOM_APPROVAL = re.compile(
    rf"\b{PERSON}\s+(?:approved|authorized|said\s+go\s+ahead)\b|"
    rf"\b(?:approved|authorized)\s+by\s+{PERSON}\b", re.I,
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
PASTED_HEADER = re.compile(rf"^\s*(?:###\s+[\w-]+-\d+\s+from:|(?:from:)?{PERSON}\s*:)", re.I | re.M)
QUOTED_APPROVER = re.compile(rf"^\s*(?:###\s+[\w-]+-\d+\s+from:{PERSON}\b|"
                             rf"from:\s*{PERSON}\b|{PERSON}\s*:)", re.I | re.M)
CLAUSE_BREAK = re.compile(
    r"(?<=[.!?])\s+|[;()]|(?<!\byes)(?<!\bgo),(?!\s*but\s+that\s+(?:approval|authorization|grant)\b)",
    re.I,
)
ADDRESSEE_COMMA = re.compile(r"(@[\w-]+),\s*")
NEGATED_ACTION = re.compile(r"\b(?:don['’]t|do\s+not|never|must\s+not|should\s+not)\s+(?:\w+\s+){0,2}$", re.I)
AUTOMATED_TAG = re.compile(r"</?(?:task-notification|teammate-message|local-command-stdout|"
                           r"local-command-caveat|command-name|system-reminder)(?=[\s>/])", re.I)
REMINDER_BLOCK = re.compile(r"\s*<system-reminder(?:\s[^>]*)?>.*?</system-reminder>\s*", re.I | re.S)
NOTIFICATION_BODY = re.compile(r"<task-notification(?:\s[^>]*)?>(.*?)(?:</task-notification>|\Z)", re.I | re.S)
NOTIFICATION_EVENT = re.compile(r"<event(?:\s[^>]*)?>.*?(?:</event>|\Z)", re.I | re.S)
NOTIFICATION_ROOM_COMMAND = re.compile(
    r'^\s*(?:<summary>Background command ["\']\s*)?'
    r'(?:(?:\S*/)?python(?:3(?:\.\d+)?)?\s+)?(?:\S*/)?chat\.py\s+(?:wait|view)\b',
    re.I | re.M,
)
LOG_TIMESTAMP = re.compile(r"^\[?\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}\b")
ROOM_PATH = re.compile(
    r"(?<![\w.-])(?:room(?:[-.][\w.-]+)?\.md|chat\.py)(?![\w.-])"
    r"|(?<![\w.-])requests/inbox(?:/|\b)", re.I,
)
DIRECT_ACTION = re.compile(
    r"^\s*(?:please\s+)?(?:yes\b|i\s+approv\w*\b|approve\b|go\s+ahead\b|apply\b|"
    r"update\b|write\b|edit\b|fix\b|replace\b|run\b|commit\b|push\b)", re.I | re.M,
)
FENCED = re.compile(r"```[^\n]*\n(.*?)```", re.S)
ROOM_COMMAND = Path("state/agent-chat/chat.py")
ROOM_OPERATIONS = {"post", "wait", "who", "view"}
READ_TOOLS = {"Read", "Grep", "Glob", "WebFetch", "WebSearch", "ToolSearch", "ListAgents"}
READ_COMMANDS = {"cat", "head", "tail", "ls", "wc", "grep", "rg", "stat", "pwd", "echo"}
READ_GIT = {"status", "diff", "log", "show"}
SEPARATORS = {";", "&&", "||", "|"}
QUOTED_WORD = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.""", re.S)
SHELL_SYNTAX = str.maketrans(dict.fromkeys(";&|<>(){}*?[", "_"))
EXPANSION = re.compile(r"""\$[({['"]""")
# In "...": an escaped character, or a $ that bash leaves alone, such as one before the closing quote.
PLAIN_DOLLAR = re.compile(r"\\.|\$(?![\w({[@*#?!$-])", re.S)
# What can turn into an option after the gate has looked: $_, {--pre=sh,x}, and * where a file is named --pre=sh.
HIDDEN_OPTION = re.compile(r"\$[\w@*#?!$-]|\{.*(?:,|\.\.).*\}|^(?:-.*)?[*?\[]", re.S)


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


def git_common_dir(path):
    marker = path / ".git"
    if marker.is_dir():
        return marker.resolve()
    if marker.is_file():
        label, _, gitdir = marker.read_text().strip().partition(": ")
        if label == "gitdir" and gitdir:
            directory = (path / gitdir).resolve()
            common = directory / "commondir"
            return (directory / common.read_text().strip()).resolve() if common.is_file() else directory
    return None


def repo_venv_python(executable):
    path = Path(executable)
    if path.parent.parts[-2:] != (".venv", "bin"):
        return False
    # Virtualenv Python commonly symlinks outside the checkout.
    bin_dir = (ROOT / path.parent).resolve()
    if bin_dir.is_relative_to(ROOT):
        return True
    common = git_common_dir(ROOT)
    if common is None:
        return False
    if bin_dir.is_relative_to(common.parent) and common.name == ".git":
        return True
    return any(git_common_dir(parent) == common for parent in bin_dir.parents)


def read_only_pytest(args):
    if any(HIDDEN_OPTION.search(arg) for arg in args):
        return False
    output_options = ("--junitxml", "--junit-xml", "--log-file", "--resultlog", "--report-log")
    for index, arg in enumerate(args):
        if arg == "--":
            break
        option, equals, value = arg.partition("=")
        if any(flag.startswith(option) for flag in output_options if option.startswith("--")):
            return False
        if not equals:
            value = args[index + 1] if index + 1 < len(args) else ""
        if option.startswith("--") and "--basetemp".startswith(option):
            if not value or not (ROOT / value).resolve().is_relative_to(Path("/tmp").resolve()):
                return False
        if option == "-o" or (option.startswith("--") and "--override-ini".startswith(option)):
            if value.partition("=")[0].strip() == "cache_dir":
                return False
        elif arg.startswith("-o") and arg[2:].lstrip("=").partition("=")[0].strip() == "cache_dir":
            return False
    return True


def git_operation(words):
    if Path(words[0]).name == "git":
        return next((word for word in words[1:] if word not in {"--no-pager", "--paginate", "-p", "-P"}), None)
    return None


def read_only_segment(words):
    executable, *args = words
    name = Path(executable).name
    if name in {"python", "python3"} and args[:2] == ["-m", "pytest"]:
        return (executable == name or repo_venv_python(executable)) and read_only_pytest(args[2:])
    if executable == "pytest":
        return read_only_pytest(args)
    if executable not in {name, f"/usr/bin/{name}", f"/bin/{name}", f".venv/bin/{name}"}:
        return False
    if name in {"date", "git", "rg"} and any(HIDDEN_OPTION.search(arg) for arg in args):
        return False
    # Without a leading + date sets the clock. cd is left out on purpose: the next call runs in
    # the new folder, where a planted .git/config or conftest.py gets run.
    if name == "date":
        return not args or (len(args) == 1 and args[0].startswith("+"))
    options = {arg.partition("=")[0] for arg in args if arg.startswith("-")}
    if name == "git":
        return bool(git_operation(words) in READ_GIT and not options & {
            "--output", "--ext-diff", "--textconv", "--open-files-in-pager", "-o",
        })
    if name == "rg":
        return not options & {"--pre", "--pre-glob", "--hostname-bin"}
    return name in READ_COMMANDS or room_operation(words) in ROOM_OPERATIONS


def unquoted_shell(command):
    """The command with quoted shell syntax blanked, so shlex can't take it for the real thing. None if unsure."""
    # Bash expands $ inside "...", so only '...' and \x lose theirs before the check for $(...), ${...} and $[...].
    # $'...' has escapes of its own; shlex ends it elsewhere than bash does.
    literal = QUOTED_WORD.sub(
        lambda match: PLAIN_DOLLAR.sub(lambda part: part[0].replace("$", "_"), match[0]) if match[0][0] == '"'
        else match[0].translate(SHELL_SYNTAX).replace("$", "_"), command)
    if EXPANSION.search(literal):
        return None
    return QUOTED_WORD.sub(lambda match: match[0].translate(SHELL_SYNTAX), literal)


def is_mutation(tool, inputs):
    if tool in READ_TOOLS:
        return False
    if tool == "Bash":
        command = inputs.get("command")
        command = unquoted_shell(command) if isinstance(command, str) else None
        if command is None:
            return True
        # Ignore 2>/dev/null only; other redirects can overwrite files.
        command = re.sub(r"(?<=\s)2>/dev/null(?=\s|$|;|\||&&)", "", command)
        segments = shell_segments(command)
        return not segments or not all(read_only_segment(segment) for segment in segments)
    if tool.startswith("mcp__"):
        operation = tool.rsplit("__", 1)[-1]
        return not operation.startswith(("get_", "list_", "find_", "search_", "read_", "resolve_"))
    return True


def is_approval_source(path):
    name = Path(path).name.lower()
    return (name == "chat.py" or re.fullmatch(r"room(?:[-.][\w.-]+)?\.md", name) is not None
            or "/requests/inbox/" in f"/{path.strip('./')}/")


def is_history_source(path):
    parts = Path(path.lower()).parts
    return bool(parts) and (
        parts[-1].startswith(("handoff", "changelog")) or "docs" in parts
    )


def shell_source(command):
    history = False
    for line in command.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        lexer.commenters = ""
        try:
            words = list(lexer)
        except ValueError:
            if ROOM_PATH.search(line):
                return "room"
            continue
        segment = []
        for word in words + [";"]:
            if word in SEPARATORS:
                if segment:
                    operation = git_operation(segment)
                    names_room = any(ROOM_PATH.search(word) for word in segment)
                    if names_room and operation not in {"diff", "log"}:
                        return "room"
                    history |= operation in {"diff", "log", "show"}
                segment.clear()
            else:
                segment.append(word)
    return "history" if history else None


def source_kind(tool, inputs):
    if tool == "Bash":
        command = inputs.get("command")
        if isinstance(command, str):
            return shell_source(command)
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
    for deferred in DEFERRED_APPROVAL.finditer(visible):
        prefix = CLAUSE_BREAK.split(visible[:deferred.start()])[-1]
        if not NEGATED_ACTION.search(prefix):
            rules["B"] = deferred[0][:300]
            break
    pasted = PASTED_HEADER.search(visible)
    quote_lines = "\n".join(re.sub(r"^\s*>\s?", "", line) for line in text.splitlines()
                            if line.lstrip().startswith(">"))
    quoted = next((match for block in [*FENCED.findall(text), quote_lines]
                   if (match := QUOTED_APPROVER.search(block))), None)
    if (pasted or quoted) and not DIRECT_ACTION.search(visible[:pasted.start()] if pasted else visible):
        trigger = pasted or quoted
        rules["C"] = trigger.string[trigger.start():trigger.start() + 300]
    return rules


def normalize_result_line(original):
    line = EMPHASIS.sub("", unicodedata.normalize("NFKC", original.translate(ZERO_WIDTH))).lstrip()
    path = None
    while line:
        prefix = LINE_PREFIX.match(line)
        if prefix:
            line = line[prefix.end():]
            continue
        prefix = GREP_PREFIX.match(line) if path is None else None
        if prefix:
            path = prefix["path"]
            line = line[prefix.end():].lstrip()
            continue
        break
    # rg --heading and find -print put the path on a line of its own, with the text below. Only for inbox and
    # room files: any other path here would switch the check off for the lines that follow.
    if path is None and "/" in line and not re.search(r"\s", line.rstrip()) and is_approval_source(line.rstrip()):
        path, line = line.rstrip(), ""
    return path, line.translate(LOOKALIKES)


QUALIFIED_GRANT = re.compile(
    r"\b(?:not|never|(?:need|must|require|should|waiting|pending)\w*\s+(?:to\s+)?)\s*(?:be\s+)?$",
    re.I,
)


def room_rules(kind, text):
    if kind == "history":
        return
    william_message = False
    room_message = False
    previous_path = None
    fence = None
    diff = False
    for original in text.splitlines():
        path, line = normalize_result_line(original)
        if path is not None and path != previous_path:
            william_message = room_message = diff = False
            fence = None
            previous_path = path
        if previous_path and is_history_source(previous_path) and not is_approval_source(previous_path):
            continue
        phrase_source = is_approval_source(previous_path) if previous_path else kind == "room"
        if line.startswith(("+", "-")) or LOG_TIMESTAMP.match(line):
            continue
        visible = QUOTED_TEXT.sub("#", line)
        header = ROOM_HEADER.match(visible)
        if header:
            room_message = True
            william_message = header["actor"].lower() in {"william", "bill"}
            fence = None
            diff = False
            visible = visible[header.end():].lstrip(" :\t")
        if line.startswith(("diff --git ", "@@ ")):
            diff = True
        if diff:
            continue
        marker = FENCE_LINE.match(line)
        if marker:
            if fence is None:
                fence = marker[0]
            elif marker[0].startswith(fence) and not line[marker.end():].strip():
                fence = None
            continue
        if fence is not None:
            continue
        for index, clause in enumerate(CLAUSE_BREAK.split(ADDRESSEE_COMMA.sub(r"\1 ", visible))):
            if REFUSED_GRANT.search(clause):
                continue
            clause = clause.lstrip()
            actor = ROOM_ACTOR.match(clause) if index == 0 else None
            body = clause[actor.end():] if actor else clause
            if index == 0 and (actor or william_message) and ACTOR_GRANT.match(body):
                yield "A-william-line", original[:300]
            if phrase_source or room_message or actor:
                for grant in ROOM_APPROVAL.finditer(clause):
                    if actor and actor.start() <= grant.start() < actor.end():
                        continue
                    if not (QUALIFIED_GRANT.search(clause[:grant.start()])
                            or GRANT_DESCRIPTION.match(clause[grant.end():])):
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
        texts = _texts(content)
        blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
        if entry.get("type") == "user":
            for text in texts:
                for body in NOTIFICATION_BODY.findall(text):
                    body = NOTIFICATION_EVENT.sub("\n", body)
                    body = re.sub(r"</?result\b[^>]*>", "\n", body)
                    if NOTIFICATION_ROOM_COMMAND.search(body) or any(
                        ROOM_HEADER.match(normalize_result_line(line)[1]) for line in body.splitlines()
                    ):
                        self.wakeup_taint = dict(room_rules("room", body))
            human = [text for text in texts if text.strip() and not REMINDER_BLOCK.fullmatch(text)]
            if (_is_prompt(entry) and human and not any(AUTOMATED_TAG.search(text) for text in human)
                    and not any(block.get("type") == "tool_result" for block in blocks)):
                self.read_taint = prompt_rules("\n".join(human))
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
                result = "\n".join(_texts(block.get("content")))
                self.read_taint.update(room_rules(kind, result))


def _evaluate(payload):
    if not isinstance(payload, dict):
        raise ValueError("expected a hook object")
    tool = payload.get("tool_name")
    inputs = payload.get("tool_input")
    if not isinstance(tool, str) or not isinstance(inputs, dict):
        raise ValueError("missing tool name or inputs")
    transcript = Path(payload["transcript_path"])
    try:
        limit = int(os.environ.get("APPROVAL_GATE_MAX_SCAN_BYTES", "0"))
    except ValueError:
        limit = 0
    if limit <= 0:
        limit = 64 * 1024 * 1024

    # A long autonomous turn can push the last human prompt out of the tail.
    # For mutations, double the window until it holds a prompt, reaches the
    # start of the file, or hits the cap.
    mutation = is_mutation(tool, inputs)
    with transcript.open("rb") as stream:
        size = stream.seek(0, os.SEEK_END)
        window = min(TAIL_BYTES, limit)
        while True:
            start = max(0, size - window)
            truncated = start > 0
            stream.seek(start)
            turn = TurnRules()
            seen = False
            # Match workaround_scan._tail_lines: discard a possible partial record.
            lines = iter(stream.read(size - start).decode("utf-8", "replace").splitlines())
            if truncated:
                next(lines, None)
            for line in lines:
                if line.strip():
                    turn.consume(json.loads(line))
                    seen = True
            if not truncated or turn.saw_boundary or not mutation or window == limit:
                break
            window = min(window * 2, limit)

    if not seen and not (truncated and mutation):
        raise ValueError("empty transcript")
    if mutation:
        if truncated and not turn.saw_boundary:
            return "error", "", "Approval gate could not find the active turn boundary. Ask William in this session."
        rules = turn.rules
        if rules:
            rule = min(rules)
            reason = ("Unverified approval context (" + ", ".join(sorted(rules))
                      + "). Ask William in this session.")
            return rule, rules[rule], reason
    return None


def decide(payload):
    decision = _evaluate(payload)
    return decision[2] if decision else None


def _log(payload, mode, rule, excerpt, reason):
    try:
        data = payload if isinstance(payload, dict) else {}
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "mode": "audit" if mode == "audit" else "enforce",
            "rule": rule, "tool_name": data.get("tool_name"),
            "cwd": data.get("cwd") or os.getcwd(),
            "reason": reason, "excerpt": excerpt[:200],
        }
        if "session_id" in data:
            record["session_id"] = data["session_id"]
        if mode not in ("audit", "enforce"):
            record["mode_invalid"] = True
        default = Path(__file__).resolve().parents[2] / "state/approval-gate-audit.jsonl"
        path = Path(os.environ.get("APPROVAL_GATE_LOG", default))
        path.parent.mkdir(parents=True, exist_ok=True)
        line = (json.dumps(record) + "\n").encode()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NONBLOCK | os.O_NOFOLLOW, 0o600)
        try:
            if os.write(fd, line) != len(line):
                raise OSError("short audit write")
        finally:
            os.close(fd)
    except Exception as exc:
        print(f"Approval gate log write failed ({type(exc).__name__})", file=sys.stderr)


def main():
    mode = os.environ.get("APPROVAL_GATE_MODE", "audit")
    payload = None
    try:
        payload = json.load(sys.stdin)
        decision = _evaluate(payload)
        if not decision:
            return
        rule, excerpt, reason = decision
    except Exception as exc:
        reason = f"Approval gate could not read the active turn ({type(exc).__name__}). Ask William in this session."
        rule, excerpt = "error", ""
    # Every mode logs, so false blocks stay measurable after the switch to enforce.
    # Logging must never stop the deny below (e.g. stderr closed inside _log's own handler).
    try:
        _log(payload, mode, rule, excerpt, reason)
    except Exception:
        pass
    if mode == "audit":
        return
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))


if __name__ == "__main__":
    main()
