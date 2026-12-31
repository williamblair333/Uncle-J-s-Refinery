"""Lint an agy brief before it spends quota: catch instructions agy is not allowed to follow.

Why: 2026-11-01 two agy jobs failed on rules that lived only in a memory note ("agy job briefs:
main checkout, bare commands, nothing outside cwd, read-don't-run checks"). The brief asked agy
to `git checkout -b` (denied), to read a file under ~/.code-index (outside its readable roots)
and to run `.venv/bin/python -m pytest` (not matched by `command(python)`). Each burned a run.

Rules come from features/antigravity/permissions.json, so changing agy's allow list changes the
lint with no code edit:
  * a command the brief tells agy to run ("Run: X", "run `X`") whose prefix is denied, or that no
    allow rule covers;
  * a request to make or switch a git branch (agy works in the main checkout, `git checkout` is denied);
  * an existing path the brief asks agy to read, outside every read_file(...) root and outside cwd.
Negated instructions ("do not run git", "never touch /x") are not requests. Nor is a command the sender
will run ("I'll run `x`"), a run that already happened ("second run: changed=0"), what some file must run
("its %post section must run `x`"), or a path the brief only mentions (a shebang, a line to write).
Anything in a fence labelled `content` is text, never a request.
"""
from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path

PERMISSIONS = Path(__file__).resolve().parents[2] / "features" / "antigravity" / "permissions.json"

_NEG = re.compile(r"\b(?:do\s+not|don['’]?t|can['’]?t|cannot|never|no|without|avoid|not)\b[^.\n]{0,40}$", re.I)
_RUN = re.compile(r"\b[Rr]un(?:\s+it\s+with|\s+this|\s+the\s+tests?\s+with)?\s*:\s*(.+)$", re.M)
_RUN_TICK = re.compile(r"\b[Rr]un\s+`([^`\n]+)`")
_BRANCH = re.compile(
    r"\b(?:create|make|open|start|work\s+on|switch\s+to|check\s*out|use)\s+(?:a\s+|the\s+)?(?:new\s+)?"
    r"(?:git\s+|feature\s+)?branch\b|\bgit\s+(?:checkout|switch)\s+-[bc]\b|\bnew\s+(?:git\s+)?branch\s+`",
    re.I)
_PATH = re.compile(r"(?<![\w/:.])(/(?!/)[^\s'\"`<>|;,)]+|~/[^\s'\"`<>|;,)]+)")
# A fenced block labelled as literal content is text for agy to write, not something to read: flashcards that ask
# "What belongs in /etc/modprobe.d?" name a path without asking for it. Shell, unlabelled and other fences are checked.
_CONTENT_FENCE = re.compile(r"^(`{3,}|~{3,})[ \t]*(?:content|text|txt|plain|md|markdown)[ \t]*\n.*?^\1[ \t]*$",
                            re.M | re.S | re.I)


# What stands right before "run" when it isn't an instruction to agy (from a replay of 1,171 real briefs,
# 2026-12-25): the sender's own check, "run" as a noun, a `run:` key, or a file or script that runs it.
_NOT_ASKED = re.compile(
    r"(?:\bI(?:\s+will|['’]ll)\s+(?:also\s+|then\s+)?|\bI['’]ll\s+check(?:\s+it)?:\s*"
    r"|\b(?:a|an|the|this|that|each|every|first|second|third|last|next|final|previous|live|real|smoke|dry|case|"
    r"test|(?!re-)[a-z]+-[a-z]+)\s+"
    r"|`|\basked\s+to\s+"
    r"|\b(?!(?:you|agy)\b)[\w%]+\s+(?:must|should|may|might|will)\s+(?:also\s+|then\s+)?)$", re.I)
# Words that make a path something to read. `cat` and friends count only at the start of a line (a shell block).
_READ_CUE = re.compile(
    r"(?<![\"'`\w-])(?:read(?!\s+-)|see|look\s+(?:at|in)|inspect|open(?=\s+[/~`])|summari[sz]e|"
    r"(?:is|are|lives?)\s+(?:now\s+)?(?:at|in)|are\s+the\s+files?)\b"
    r"|^\s*(?:\$\s*)?(?:cat|less|head|tail|grep)\b", re.I | re.M)
_LIST_OF_INPUTS = re.compile(r"\b(?:sources?|inputs?)\b", re.I)
_LIST_ITEM = re.compile(r"[ \t]*(?:[-*]|\(?\w{1,3}[.)])[ \t]")
_CHAIN = re.compile(r"&&|\|\||;|\|")


def load_rules(path: Path = PERMISSIONS) -> tuple[list[str], list[str], list[str]] | None:
    """(allowed command prefixes, denied command prefixes, readable path roots), or None."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    def pick(kind: str, key: str) -> list[str]:
        out = []
        for rule in data.get(kind, []):
            m = re.fullmatch(rf"{key}\((.*)\)", rule)
            if m:
                out.append(m.group(1))
        return out
    return pick("allow", "command"), pick("deny", "command"), pick("allow", "read_file")


def _negated(text: str, start: int) -> bool:
    line_start = text.rfind("\n", 0, start) + 1
    return bool(_NEG.search(text[line_start:start]))


def _split_chain(cmdline: str) -> list[str]:
    """Split on && || ; | outside quotes: the | in grep -E "a|b" doesn't start a new command."""
    parts, last, quote, i = [], 0, "", 0
    while i < len(cmdline):
        ch = cmdline[i]
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'" and cmdline.find(ch, i + 1) != -1:
            quote = ch
        elif m := _CHAIN.match(cmdline, i):
            parts.append(cmdline[last:i])
            last = i = m.end()
            continue
        i += 1
    return [p.strip() for p in parts + [cmdline[last:]]]


def _segments(cmdline: str) -> list[list[str]]:
    cmdline = cmdline.strip()
    if m := re.match(r"`([^`\n]+)`", cmdline):  # Run: `git diff a...b` (PR 5: what it does)
        cmdline = m.group(1)
    cmdline = cmdline.rstrip(".").strip("`")
    out = []
    for part in _split_chain(cmdline):
        try:
            words = shlex.split(part)
        except ValueError:
            words = part.split()
        while words and re.fullmatch(r"\w+=\S*", words[0]):  # FOO=1 cmd
            words = words[1:]
        if words:
            out.append(words)
    return out


def _covered(words: list[str], prefixes: list[str]) -> str | None:
    joined = " ".join(words)
    for p in sorted(prefixes, key=len, reverse=True):
        if joined == p or joined.startswith(p + " "):
            return p
    return None


# q64 (12-06): review briefs ask numbered questions about commands ("(2) If a script does run `git push`,
# is the hook skipped?"). A sentence that ends in "?" and doesn't start with "Run" names a command
# without asking agy to run it. A sentence ends at . ! ? followed by space, or at a line end.
_ITEM = re.compile(r"\s*(?:\(?\d{1,3}[.)]|\(?[A-Za-z][.)]|[-*])\s+")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)|\n")
_REQUEST_FORM = re.compile(r"\b(?:(?:can|could|would|will)\s+you|please|I['’]?d\s+like\s+you\s+to|go\s+ahead\s+and)\b",
                           re.I)


def _question_about(prompt: str, start: int, end: int) -> bool:
    begin = 0
    for b in _SENTENCE_END.finditer(prompt, 0, start):
        begin = b.end()
    stop = _SENTENCE_END.search(prompt, end)
    if not stop or prompt[stop.start()] != "?":
        return False
    sentence = prompt[begin:stop.start()]
    if item := _ITEM.match(sentence):
        sentence = sentence[item.end():]
    if _REQUEST_FORM.search(prompt[begin:end]):
        return False  # "Can you run `x`?", "Please run `x`?": a polite request is still a request
    return not re.match(r"\s*[Rr]un\b", sentence)  # "Run `x` and tell me: does it work?" still asks


def _in_content(prompt: str):
    spans = [f.span() for f in _CONTENT_FENCE.finditer(prompt)]
    return lambda at: any(a <= at < b for a, b in spans)


# "Write your report to `review/x.md`" at the start of a sentence, or after and/then/also/please.
_WRITE_TO = re.compile(
    r"(?:^[ \t]*(?:[-*]|\(?\w{1,3}[.)])?[ \t]*(?:\*\*)?|[.:!?][ \t]+|\b(?:and|then|also|please)[ \t]+)"
    r"(?:write|save|create)\b(?P<what>[^.\n`\"]{0,60}?)[ \t]`?"
    r"(?P<path>(?:~|\.{1,2})?/?(?:[\w.@+-]+/)*[\w@+-][\w.@+-]*\.[A-Za-z]{1,5})`?(?=[\s,;:.)]|$)", re.I | re.M)
_NOT_THE_OUTPUT = re.compile(r"\b(?:from|like|matching|using|in|with|for|than)\b", re.I)
_PLACEHOLDER = re.compile(r"(?:^|[/_-])(?:[A-Z]{2,}|NN\w*|YYYY\w*)(?=[/_-])|\.git$")


def missing_outputs(prompt: str, cwd: str) -> list[str]:
    """Files the brief asks for that don't exist: call it after an agy or Codex job.

    2026-11-29: a review came back ok though it had only echoed the brief and written no report.
    """
    in_content = _in_content(prompt)
    missing = {}
    for m in _WRITE_TO.finditer(prompt):
        raw = m.group("path")
        if (in_content(m.start()) or _negated(prompt, m.start("path")) or _NOT_THE_OUTPUT.search(m.group("what"))
                or _PLACEHOLDER.search(raw)):
            continue
        if not os.path.exists(os.path.join(cwd, os.path.expanduser(raw))):
            missing[raw] = True
    return list(missing)


def _asks_to_read(prompt: str, start: int) -> bool:
    """Does the sentence before the path, or the line that introduces its list, say to read it?"""
    if prompt[max(0, start - 2):start] == "#!":
        return False
    begin = 0
    for b in _SENTENCE_END.finditer(prompt, 0, start):
        begin = b.end()
    sentence = prompt[begin:start]
    if any(not _NEG.search(sentence[:cue.start()] + " ") for cue in _READ_CUE.finditer(sentence)):
        return True
    lines = prompt[:start].split("\n")
    if not _LIST_ITEM.match(lines[-1]):
        return False
    intro = next((ln for ln in reversed(lines[:-1]) if ln.strip() and not _LIST_ITEM.match(ln)), "")
    return intro.rstrip().endswith(":") and bool(_READ_CUE.search(intro) or _LIST_OF_INPUTS.search(intro))


def run_requests(prompt: str) -> list[str]:
    found = []
    in_content = _in_content(prompt)
    for rx in (_RUN, _RUN_TICK):
        for m in rx.finditer(prompt):
            line = prompt[prompt.rfind("\n", 0, m.start()) + 1:m.start()]
            if in_content(m.start()) or _NOT_ASKED.search(line):
                continue
            if not _negated(prompt, m.start()) and not _question_about(prompt, m.start(), m.start(1)):
                found.append(m.group(1))
    return found


_WORD = re.compile(r"[a-z0-9']+")


def echoed_runs(prompt: str, text: str, n: int = 8) -> list[str]:
    """Runs of n or more words that appear in both the brief and agy's new text.

    Why: 2026-11-06 agy pasted brief phrases ("do NOT make the client indemnify the contractor")
    into contract drafts. A brief that lists exact phrases to check for rewards copying them.
    Each run is reported once, at its longest.
    """
    p, t = _WORD.findall(prompt.lower()), _WORD.findall(text.lower())
    if len(p) < n or len(t) < n:
        return []
    grams = {tuple(p[i:i + n]) for i in range(len(p) - n + 1)}
    runs, i = [], 0
    while i <= len(t) - n:
        if tuple(t[i:i + n]) in grams:
            j = i + n
            while j < len(t) and tuple(t[j - n + 1:j + 1]) in grams:
                j += 1
            runs.append(" ".join(t[i:j]))
            i = j
        else:
            i += 1
    return runs


def lint(prompt: str, cwd: str, rules=None, scratch: str = "") -> list[str]:
    """Problems with the brief, each naming the rule and the fix. Empty means send it.

    scratch: the host folder this job's sandbox shows as well (ask_agy.scratch_dir)."""
    problems: list[str] = []
    rules = load_rules() if rules is None else rules
    if rules is not None:
        allow, deny, _ = rules
        for req in run_requests(prompt):
            for words in _segments(req):
                cmd = " ".join(words)
                if words[0].startswith((".venv/", "./.venv/")) or "/bin/" in words[0]:
                    problems.append(f"run `{cmd}`: agy's allow rules match bare commands only "
                                    f"(`python3 -m pytest`, `pytest`), not {words[0]}")
                elif d := _covered(words, deny):
                    problems.append(f"run `{cmd}`: `{d}` is denied to agy; run it yourself after")
                elif not _covered(words, allow):
                    problems.append(f"run `{cmd}`: no allow rule covers `{words[0]}`; have agy read "
                                    "the check and run it yourself")
    in_content = _in_content(prompt)
    for m in _BRANCH.finditer(prompt):
        if not _negated(prompt, m.start()) and not in_content(m.start()):
            problems.append(f"'{m.group(0)}': agy works in the main checkout and `git checkout` is "
                            "denied; make the branch yourself before or after")
            break
    # The sandbox has its own empty /tmp, whatever agy's rules allow there: a review on 12-31 found no file.
    roots = [os.path.abspath(cwd)] + [r.rstrip("/") for r in (rules[2] if rules else [])
                                      if not (r.rstrip("/") + "/").startswith("/tmp/")]
    if scratch:
        roots.append(os.path.abspath(scratch))
    seen = set()
    for m in _PATH.finditer(prompt):
        raw = m.group(1).rstrip(".:!?")
        p = os.path.abspath(os.path.expanduser(raw))
        if (p in seen or p.startswith("/dev/") or _negated(prompt, m.start()) or in_content(m.start())
                or not _asks_to_read(prompt, m.start())):
            continue
        seen.add(p)
        if not os.path.exists(p):
            continue  # a path that doesn't exist is description, not a read target
        if p.count("/") < 2:
            continue  # "a fake /proc", "/run": a bare top-level dir is description, never the file to read
        if any(p == r or p.startswith(r + "/") for r in roots):
            continue
        problems.append(f"{raw}: outside agy's readable roots ({', '.join(roots)}); paste the "
                        "needed lines into the brief instead"
                        + (f", or copy the file to {scratch}" if scratch else ""))
    return problems
