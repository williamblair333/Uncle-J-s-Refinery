#!/usr/bin/env python3
"""PreToolUse (Bash) stall guard: refuse waits that can hang without anyone being told.

A background Bash command notifies its session only when it exits. Anything that can hang
without exiting, or exit with the wrong status, leaves the session idle until William asks.
On 2026-11-21 that cost write-well 2 h (two `ps | grep` waits matched each other), mtw2 3 h
(a `pgrep -f` matched its own `bash -c` line, in a loop with no clock) and hid a RAM stop
behind `| tail`. This merges write-well's comfy_guard.py and mtw2's preflight_waits.py.

Refused every time (exit 2, the reason on stderr):
1. self-match: a `pkill -f PAT`, or a `pgrep -f PAT` used as a test (loop or `if`
   condition, `&&`/`||`, `$(…)`, a count), or a `ps | grep PAT` wait, where PAT also matches
   elsewhere in the same command. The harness runs every command through `bash -c` (ssh
   does the same remotely), so the command is a process whose argv holds that text.
2. no-clock: a run_in_background `while/until … do … sleep … done` loop with no clock
   (SECONDS, date … +%, timeout, a counter): it ends only on success, so a hang is silent.
   (A foreground loop is already cut off by the Bash tool's own timeout.)
5. masked-status: `pytest | tail -1 && git commit`. A pipe reports its last stage, so the
   commit runs whether the tests passed or not. Refused when a test, a check or a git step
   is piped into a filter and a commit, push, merge or PR hangs on it with `&&`, without
   pipefail. A pipe hid a failure here on 2026-11-01, and mtw2 merged a red test on 11-05.
Advice, refused once per session per rule (the retry goes through), because the 30-day
replay (2026-11-22: 20,148 Bash calls, 875 in the background) had them on 49 and 62 calls
even once per session, and on 292 and 781 calls in all:
3. hidden-exit: a background command piped into another without `set -o pipefail`: the
   exit status the session is told is the last stage's (`tail`'s), not the job's.
4. no-deadline: a background command with no `timeout N`: if it hangs, no notification
   ever comes. `# no-deadline: <why>` marks a server meant to run until stopped.
   Neither fires on what can't hang or hide anything (2026-12-26, from the real refusals): steps
   that are all short, such as `sleep 45; bash scripts/qf-alert.sh "…"`, and a pipe that only
   reads a file after the job's own status was printed (`job > log 2>&1; echo "rc=$?"; tail log | cut …`).
And advice once per set of sessions, not once per rule:
6. session-kill: a kill, pkill, killall or `tmux kill-...` that would end a Claude session other
   than this one or the ones it started, because the target is that session or something it runs
   under. On 2026-11-06 `kill -TERM` on the terminal ended seven other sessions, three of which
   never said they had parked. The running processes are looked up (/proc, pgrep, tmux), so a
   kill that hits no session passes. Not seen: a PID in a variable, a kill over ssh, a script
   that kills, and any machine without /proc.

Text the shell treats as data (quoted arguments, heredoc bodies, comments) is not read as
commands, except a quoted string or heredoc handed to `bash -c`/`sh -c`/`ssh`.
Reads the hook payload on stdin. Exit 0 = go, 2 = refused (reason on stderr).
Per-session advice state: ~/.claude/state/stall-guard/<session>.json.
Tests: tests/test_stall_guard.py. Bench: `just hook-bench --hook stall-guard`.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shlex
import subprocess
import sys
from pathlib import Path

MAX_SCAN = 50_000  # a longer command is data (a pasted file); judging it isn't worth the time
ADVICE = ("hidden-exit", "no-deadline", "session-kill")
STATE = Path(os.environ.get("STALL_GUARD_STATE") or Path.home() / ".claude" / "state" / "stall-guard")
# a quoted string or heredoc that the shell runs as code
_CODE_OPENER = re.compile(r"(?:\bssh\b[^;&|\n]*|\b(?:ba|z|da)?sh\s+(?:-\w+\s+)*-\w*c\s*|\beval\s+)$")
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")
_SHELL_WORD = re.compile(r"(?:^|[\s;&|(])(?:(?:ba|z|da)?sh|ssh)(?=\s|$)")
PGREP_AT = re.compile(r"(?<![\w./-])p(grep|kill)\b")
PS_AT = re.compile(r"(?<![\w./-])ps\b")
LOOP_KW = re.compile(r"\b(?:until|while)\b")
DO_KW = re.compile(r"(?:;|\n)\s*do\b")
DONE_KW = re.compile(r"\bdone\b")


class Loop:
    """One `while/until COND; do BODY; done`, found by a forward scan (linear, unlike a
    backtracking regex over a 20 KB heredoc). Nested loops end at the first `done`."""

    def __init__(self, start: int, cond: tuple[int, int], body: tuple[int, int], end: int, code: str):
        self.start, self.end = start, end
        self.cond_start = cond[0]
        self.cond, self.body = code[cond[0]:cond[1]], code[body[0]:body[1]]


def loops(code: str):
    pos = 0
    while True:
        k = LOOP_KW.search(code, pos)
        if not k:
            return
        d = DO_KW.search(code, k.end())
        if not d:
            return
        e = DONE_KW.search(code, d.end())
        if not e:
            return
        between = DONE_KW.search(code, k.end(), d.start())
        if between is None:  # a `done` before this `do` means `while` was a word, not a loop
            yield Loop(k.start(), (k.end(), d.start()), (d.end(), e.start()), e.end(), code)
        pos = k.end()
CLOCK = re.compile(r"\bSECONDS\b|\bdate\b[^;&|\n)]*\+%|\btimeout\b|\$\(\(\s*\w+\s*[+-]|\(\(\s*\w+\s*(?:\+\+|\+=)"
                   r"|\b\w+\+\+")
TIMEOUT = re.compile(r"\btimeout\b(?:\s+-{1,2}[\w-]+(?:=\S+|\s(?![\d$\"])\S+)?)*\s+(?:\d|\$|\"\$)")
NO_DEADLINE = re.compile(r"#\s*no-deadline:\s*\S")
PGREP_VALUE_FLAGS = set("PuUGgtsFn") | {"--parent", "--euid", "--uid", "--group", "--pgroup",
                                        "--terminal", "--session", "--pidfile", "--ns", "--signal"}
GREP_VALUE_FLAGS = set("mABCef") | {"--max-count", "--regexp", "--file"}


def code_view(cmd: str) -> str:
    """The command with data blanked to spaces (same length, so offsets line up): quoted
    strings, comments, heredoc bodies. Quoted strings and heredocs run by `bash -c` / `ssh`
    are code, so they stay. Pipes and words inside data then can't look like commands."""
    out = list(cmd)
    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if c == "\\":
            i += 2
            continue
        if c in "'\"":
            j = i + 1
            while j < n and cmd[j] != c:
                j += 2 if (c == '"' and cmd[j] == "\\") else 1
            if not _CODE_OPENER.search(cmd[max(0, i - 200):i]):
                for k in range(i + 1, min(j, n)):
                    if out[k] != "\n":
                        out[k] = " "
            i = j + 1
            continue
        if c == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|("):
            j = cmd.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
            continue
        if c == "<" and cmd.startswith("<<", i) and not cmd.startswith("<<<", i):
            m = _HEREDOC.match(cmd, i)
            if m:
                line_start = cmd.rfind("\n", 0, i) + 1
                # a shell reads it (`bash <<EOF`, `ssh host <<EOF`), not `cat > x.sh <<EOF`
                runs_code = _SHELL_WORD.search(cmd[line_start:i])
                body = cmd.find("\n", m.end())
                end = re.compile(rf"^\t*{re.escape(m.group(2))}$", re.M).search(cmd, body + 1) if body >= 0 else None
                stop = end.start() if end else n
                if body >= 0 and not runs_code:
                    for k in range(body + 1, stop):
                        if out[k] != "\n":
                            out[k] = " "
                i = (end.end() if end else n)
                continue
        i += 1
    return "".join(out)


def _segment(code: str, start: int) -> str:
    """From start to the end of that simple command (unquoted ; & | newline or `)`)."""
    m = re.compile(r"[;&|\n)`]").search(code, start)
    return code[start:m.start() if m else len(code)]


def _args_pattern(seg: str, value_flags: set[str]) -> tuple[list[str], str | None]:
    """Short/long flags and the first operand (the pattern) of a pgrep/grep word list."""
    try:
        words = shlex.split(seg)[1:]
    except ValueError:
        words = seg.split()[1:]
    flags, i = [], 0
    while i < len(words):
        w = words[i]
        if w == "--":
            return flags, words[i + 1] if i + 1 < len(words) else None
        if w.startswith("--"):
            flags.append(w)
            if "=" not in w and w in value_flags:
                i += 1
        elif w.startswith("-") and len(w) > 1:
            flags.append(w)
            if w[-1] in value_flags:  # -P 1, -m 1: the value is the next word
                i += 1
        else:
            return flags, w
        i += 1
    return flags, None


def _matches_elsewhere(pattern: str, cmd: str, start: int, end: int) -> bool:
    try:
        rx = re.compile(pattern)
    except re.error:
        return False
    rest = cmd[:start] + cmd[end:]
    return bool(rx.search(rest))


def _pattern_span(cmd: str, seg_start: int, seg_len: int, pattern: str) -> tuple[int, int]:
    """Where the pattern's text sits in the raw command (quotes included), to cut it out."""
    seg = cmd[seg_start:seg_start + seg_len]
    for quoted in (f"'{pattern}'", f'"{pattern}"', pattern):
        k = seg.rfind(quoted)
        if k >= 0:
            return seg_start + k, seg_start + k + len(quoted)
    return seg_start, seg_start + seg_len


def _is_test(code: str, start: int, end: int, flags: list[str]) -> bool:
    """A pgrep whose answer decides something: a loop/if condition, &&/||, $(…), a count."""
    before = code[max(0, start - 40):start]
    after = code[end:end + 60]
    if re.search(r"(?:\b(?:while|until|if|elif)|!|\$\(|`)\s*$", before):
        return True
    if re.match(r"\s*(?:[0-9]?>\s*/dev/null\s*|2>&1\s*)*(?:&&|\|\|)", after):
        return True
    return any(f.startswith("-") and not f.startswith("--") and "c" in f for f in flags) \
        or "--count" in flags


def self_matches(cmd: str, code: str) -> list[str]:
    out = []
    for m in PGREP_AT.finditer(code):
        seg = _segment(code, m.start())
        flags, pattern = _args_pattern(cmd[m.start():m.start() + len(seg)], PGREP_VALUE_FLAGS)
        has_f = any((f.startswith("-") and not f.startswith("--") and "f" in f) or f == "--full"
                    for f in flags)
        if not pattern or not has_f or any("x" in f for f in flags if not f.startswith("--")):
            continue  # -x: the whole command line must match the pattern
        if m.group(1) == "grep" and not _is_test(code, m.start(), m.start() + len(seg), flags):
            continue  # a pgrep whose output is only read: a self-line is noise, not a hang
        if "$$" in cmd:
            continue  # `[ "$p" != "$$" ]`: it skips its own shell
        s, e = _pattern_span(cmd, m.start(), len(seg), pattern)
        if _matches_elsewhere(pattern, cmd, s, e):
            out.append(f"self-match: p{m.group(1)} -f {pattern} matches text elsewhere in this same "
                       "command, which is itself a running process (bash -c / ssh), so it finds "
                       "itself. Use a PID, pgrep -x, or a pattern found nowhere else in the command.")
    for loop in loops(code):
        for m in PS_AT.finditer(loop.cond):
            at = loop.cond_start + m.start()
            stages = re.split(r"(?<!\|)\|(?!\|)", _pipeline(cmd, at))
            if any(re.search(r"\bgrep\b.*-\w*v\w*\s+['\"]?grep\b", st) for st in stages):
                continue
            for st in stages[1:]:
                st_start = cmd.find(st, at)
                if not re.match(r"\s*grep\b", st):
                    continue
                flags, pattern = _args_pattern(cmd[st_start:st_start + len(st)].strip(), GREP_VALUE_FLAGS)
                if not pattern or any("v" in f for f in flags if not f.startswith("--")):
                    continue
                s, e = _pattern_span(cmd, st_start, len(st), pattern)
                if _matches_elsewhere(pattern, cmd, s, e):
                    out.append(f"self-match: `ps | grep {pattern}` in a wait loop matches this same "
                               "command line, so the wait never ends (two such waits wait on each "
                               "other). Wait on a PID (`wait $pid`, `tail --pid`) or a lock instead.")
    return out


def _pipeline(code: str, start: int) -> str:
    m = re.compile(r"[;&\n)]|\|\|").search(code, start)
    return code[start:m.start() if m else len(code)]


# Steps that end by themselves within moments, or after a wait of about an hour at most: a longer one is a forgotten
# wait (the longest real one is 59 minutes). qf-alert.sh limits its own calls.
_READS = r"(?:tail|head|cat|grep|cut|sort|uniq|wc|tr|ls|sed)\b"
_SHORT = re.compile(r"(?:sleep\s+(?:[1-3]?\d{1,3}(?:\.\d+)?s?|[1-5]?\dm)|cd(?:\s+\S+)?|(?:echo|printf|true)\b.*|\w+=\S*|" + _READS + r".*"
                    r"|(?:bash\s+)?(?:\S*/)?qf-alert\.sh\b.*)$", re.S)
_READ_STEP = re.compile(_READS)
_ENDLESS = re.compile(r"\btail\b[^;&|\n]*\s(?:-\w*[fF]|--follow|--retry)|/dev/(?!null\b)")
_RUNS_INSIDE = re.compile(r"\$\((?!\()|`|[<>]\(")
_REDIRECT = re.compile(r"\d*[<>]&[\d-]|&>>?")
_STATUS_KEPT = re.compile(r"\b(?:echo|printf)\b[^;&|\n]*\$\?")


def _all_short(cmd: str, code: str) -> bool:
    """Every step ends by itself soon. Unsure counts as no: a substitution, a loop, an unknown command."""
    if _RUNS_INSIDE.search(cmd) or _ENDLESS.search(code):
        return False
    plain = _REDIRECT.sub(lambda m: " " * len(m[0]), code).replace("||", ";;")  # same length: offsets still fit cmd
    for line in re.finditer(r"[^;&\n]+", plain):
        stages = line[0].split("|")
        if not all(_SHORT.match(s.strip()) for s in stages if s.strip()):
            return False
        first = cmd[line.start():line.start() + len(stages[0])]
        if _READ_STEP.match(stages[0].strip()) and not _names_a_file(first):
            return False
    return True


def _names_a_file(step: str) -> bool:
    """A reading command that was given a file. Without one it waits on stdin, which never ends in the background."""
    try:
        words = shlex.split(re.sub(r"\d*>+\s*[^\s&]+|\d*[<>]&\S+", " ", step))
    except ValueError:
        return False
    args = [w for w in words[1:] if not w.startswith("-") and not w.isdigit()]
    need = {"ls": 0, "grep": 2, "sed": 2, "tr": 99}.get(words[0], 1)  # tr takes no file name, only <
    return len(args) >= need or any(w.startswith("<") for w in args)


def _pipe_only_reads(cmd: str, code: str) -> bool:
    """Every pipe starts at a file being read, and the job before it has printed its status (or there's no job)."""
    plain = _REDIRECT.sub(lambda m: " " * len(m[0]), code)  # same length, so offsets still fit cmd
    first = None
    for m in re.finditer(r"[^;&\n]+", plain.replace("||", ";;")):
        if "|" not in m[0]:
            continue
        if not _READ_STEP.match(m[0].strip()):
            return False
        first = m.start() if first is None else first
    if first is None:
        return False
    # From the last printed status on, only short steps: a second job there would be hidden.
    start = max((m.end() for m in _STATUS_KEPT.finditer(cmd, 0, first)), default=0)
    rest = re.match(r"[^;&\n]*", code[start:]).end() + start if start else 0
    return _all_short(cmd[rest:], code[rest:])


def problems(cmd: str, background: bool = False) -> list[str]:
    if len(cmd) > MAX_SCAN:
        return []
    code = code_view(cmd)
    out = self_matches(cmd, code) + masked_status(code)
    if background:
        for loop in loops(code):
            if re.match(r"\s*read\b", loop.cond):
                continue  # `while read`: ends with its input
            raw = cmd[loop.start:loop.end]  # code_view keeps offsets; $(date …) sits in quotes
            bounded = CLOCK.search(raw) or TIMEOUT.search(cmd[:loop.start])
            if re.search(r"\bsleep\b", loop.body) and not bounded:
                out.append("no-clock: a background wait loop with no deadline or stall check ends "
                           "only on success, so a hang is silent. Track time (SECONDS / date +%s / "
                           "timeout N) and break with a STALLED or DEADLINE line.")
                break
        if re.search(r"(?<!\|)\|(?![|&])", code) and "pipefail" not in code and not _pipe_only_reads(cmd, code):
            out.append("hidden-exit: a background command piped into another reports the last "
                       "stage's exit code, so a failure reads as success. Add `set -o pipefail;` "
                       "or write to a log (`> log 2>&1`) and read it after.")
        if not TIMEOUT.search(cmd) and not NO_DEADLINE.search(cmd) and not _all_short(cmd, code):
            out.append("no-deadline: a background command with no `timeout N` never notifies if it "
                       "hangs. Prefix `timeout <secs>` (longer than it should ever take), or add "
                       "`# no-deadline: <why>` for a server meant to run until stopped.")
    return out


# An option's value. It can't start with `-`: if one word could be read as a value or as the
# next option, a run of options would be tried in every combination and never finish.
_VALUE = r"(?:\"[^\"]*\"|'[^']*'|[^-\s\"']\S*)"
# What may stand in front of a command's own name: brackets, keywords, VAR=x, wrappers.
_LEAD = (r"[\s({!]*(?:(?:then|do|else|if|time|command|exec|env|nohup|uv\s+run|nice(?:\s+-n\s*\d+|\s+-\d+)?"
         r"|timeout(?:\s+-[sk]\s+" + _VALUE + r"|\s+-\S+)*\s+[\w.$\"{}]+"
         r"|\w+=(?:\"[^\"]*\"|'[^']*'|[^\s\"'])*)\s+|(?:ba|da|z)?sh\s+-\w*c\s+['\"]\s*)*")
_GIT = r"git(?:\s+-[Cc]\s+" + _VALUE + r"|\s+-\S+)*\s+"
_SCRIPT = r"(?:python[\d.]*|bash|sh)\s+(?:-\w+\s+)*"
# A step whose failure should stop what follows.
GATE = re.compile(_LEAD + r"(?:\S*/)?(?:pytest|ruff|mypy|tsc|eslint|make"
                  r"|python[\d.]*\s+(?:-\w+\s+)*-m\s+(?:pytest|unittest|mypy|ruff)"
                  r"|" + _SCRIPT + r"\S*(?:preflight|check|test|verify|lint)[\w-]*\.(?:py|sh)"
                  r"|just\s+(?:-\S+\s+)*(?:test|check|gate|preflight|qa|lint|verify|ci|doctor)[\w-]*"
                  r"|(?:npm|pnpm|yarn)\s+(?:run\s+)?(?:test|lint|build|check)\S*"
                  r"|(?:cargo|go)\s+(?:test|build|check|clippy|vet)"
                  r"|" + _GIT + r"(?:pull|merge|rebase|cherry-pick|am|commit|push))(?![\w-])")
_ONLY_ASKS = re.compile(r"\s(?:--version|--help|--collect-only|--co|--dry-run)(?![\w-])")
# What must not run on a failure nobody saw.
ACT = re.compile(_LEAD + r"(?:\S*/)?(?:" + _GIT + r"(?:commit|push|merge)"
                 r"|gh\s+pr\s+(?:create|merge)"
                 r"|(?:" + _SCRIPT + r")?\S*(?:agit_handoff\.py|gitea_pr\.py|merge-when-ready)"
                 r"|just\s+(?:pr-merge|merge|deploy|release)[\w-]*)(?![\w-])")
FILTER = re.compile(r"\s*(?:tail|head|grep|egrep|cut|sed|awk|tee|cat|tr|sort)(?![\w-])")
_GREP_Q = re.compile(r"\s*e?grep\s+(?:-\S+\s+)*(?:-[a-zA-Z]*q|--quiet)")  # its status is the check
# A blanked quote is one unit (its newlines are data); `2>&1` and `&>` aren't operators.
_OPERATOR = re.compile(r"(?P<data>\"\s*\"|'\s*')|&&\s*|\|\||\|&?|;|\n|(?<![<>&])&(?![&>])")


def _steps(code: str):
    """(text, the operator after it) for each simple command, in order."""
    start = 0
    for m in _OPERATOR.finditer(code):
        if m.group("data") is None:
            yield code[start:m.start()], m.group().strip() or "\n"
            start = m.end()
    yield code[start:], ""


def masked_status(code: str) -> list[str]:
    if "pipefail" in code or "PIPESTATUS" in code:
        return []
    gate = piped = masked = ""  # gate: seen in this pipe; masked: hidden, and `&&` goes on
    for text, op in _steps(code.replace("\\\n", "  ")):
        if masked and ACT.match(text):
            return [f"masked-status: `{masked} | {piped} && …`: a pipe reports only its last stage, "
                    f"so this goes on to `{' '.join(text.split()[:3])}` even when `{masked}` fails. "
                    "Put `set -o pipefail;` in front of the command, or send the output to a file "
                    "(`> log 2>&1 && …`)."]
        if op in ("|", "|&"):
            if not gate and GATE.match(text) and not _ONLY_ASKS.search(text):
                gate = " ".join(text.split()[:4])
            continue
        if op == "&&":
            if gate and FILTER.match(text) and not _GREP_Q.match(text):
                masked, piped = gate, text.split()[0]
        else:
            masked = ""
        gate = ""
    return []


# ---- session-kill ----
_KILL = re.compile(r"(?<![\w./-])(?:kill|pkill|killall|tmux)(?=\s)")
# What may stand before it for it to be the command. Looked for in the last 200 characters only:
# one pattern for both parts took 0.2 s on a long heredoc, whose blanked body is all spaces.
# A quote counts only right before the word (`bash -c 'kill 1'`): with a space it closed something.
_BEFORE_KILL = re.compile(r"(?:(?:^|[;&|\n(){}`])\s*|['\"])(?:(?:then|do|else|if|time|command|exec|nohup|sudo|"
                          r"timeout\s+[\w.]+)\s+)*$")
_PGREP_SUB = re.compile(r"\$\(\s*(pgrep|pidof)\s+([^()|;&\n]*)\)")
_MAX_KILLS = 50  # kills looked at in one command, so a long one stays quick
_HARMLESS = {"0", "CONT", "STOP", "TSTP", "WINCH", "18", "19", "20", "28"}  # these end nothing
_SIGNAL = re.compile(r"-(?:SIG)?([A-Z][A-Z0-9+-]*|\d+)$")


def _processes() -> dict[int, tuple[int, str]]:
    """PID -> (parent, name) of everything running; empty where there is no /proc."""
    table = {}
    try:
        pids = [d for d in os.listdir("/proc") if d.isdigit()]
    except OSError:
        return table
    for pid in pids:
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
                stat = f.read()
        except OSError:
            continue  # it ended while we were looking
        name, _, rest = stat.partition("(")[2].rpartition(")")
        fields = rest.split()
        if len(fields) > 1 and fields[0] != "Z":
            table[int(pid)] = (int(fields[1]), name)
    return table


def _under(pid: int, table: dict[int, tuple[int, str]]) -> list[int]:
    """The process itself and everything it runs under, nearest first."""
    line = []
    while pid in table and pid not in line:
        line.append(pid)
        pid = table[pid][0]
    return line


def _ask(argv: list[str]) -> set[int]:
    """The PIDs a read-only lookup prints."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=2, stdin=subprocess.DEVNULL)
    except (OSError, ValueError, subprocess.SubprocessError):
        return set()
    return {int(w) for w in r.stdout.split() if w.isdigit()}


def _split_signal(words: list[str]) -> tuple[str, list[str]]:
    """The signal a kill sends (its name or number) and the words left over."""
    sig, rest, i = "", [], 0
    while i < len(words):
        w = words[i]
        if w in ("-s", "--signal") and i + 1 < len(words):
            sig = words[i + 1]
            i += 1
        elif w.startswith("--signal="):
            sig = w.partition("=")[2]
        elif not sig and not rest and _SIGNAL.match(w):  # only the first: `kill -9 -50` is group 50
            sig = _SIGNAL.match(w).group(1)
        else:
            rest.append(w)
        i += 1
    return sig.upper().removeprefix("SIG") or "TERM", rest


def _as_session(args: list[str]) -> list[str]:
    """kill-session's -t for list-panes, which would match a window's name first: `-t b` found the
    window "bash" of another session. A colon says it's a session; IDs (%1, @1) don't take one."""
    out = list(args)
    for i, w in enumerate(args):
        value = w if args[i - 1:i] == ["-t"] else w[2:] if w.startswith("-t") else ""
        if value and value[0] not in "%@" and ":" not in value:
            out[i] = w + ":"
    return out


def _targets(verb: str, words: list[str], table: dict[int, tuple[int, str]]) -> set[int]:
    if verb == "tmux":
        at = next((i for i, w in enumerate(words) if w.startswith("kill-")), None)
        if at is None:
            return set()
        sub, args = words[at], [w for w in words[at + 1:] if w != "-a"]

        def panes(*scope: str) -> set[int]:
            return _ask(["tmux", *words[:at], "list-panes", *scope, "-F", "#{pane_pid}"])

        if sub == "kill-server":
            return panes("-a")
        if sub == "kill-session":
            named, wider = panes("-s", *_as_session(args)), ["-a"]
        elif sub == "kill-window":
            named, wider = panes(*args), ["-s", *args]
        elif sub == "kill-pane":
            named = _ask(["tmux", *words[:at], "display-message", "-p", *args, "#{pane_pid}"])
            wider = args
        else:
            return set()
        if "-a" in words[at + 1:]:  # all but the named one
            return panes(*wider) - named if named else set()
        return named
    sig, rest = _split_signal(words)
    if sig in _HARMLESS:
        return set()
    if verb == "kill":
        if "-1" in rest:  # everything this user may signal
            return set(table)
        pids = {int(w) for w in rest if w.isdigit()}
        groups = sorted({w[1:] for w in rest if re.fullmatch(r"-[1-9]\d*", w)})
        return pids | _ask(["pgrep", "-g", ",".join(groups)]) if groups else pids
    if verb == "killall":
        user = next((rest[i + 1] for i, w in enumerate(rest[:-1]) if w in ("-u", "--user")), None)
        names = {w for i, w in enumerate(rest) if not w.startswith("-")
                 and rest[i - 1:i] not in (["-u"], ["--user"], ["-o"], ["-y"])}
        if user and not names:
            return _ask(["pgrep", "-u", user])
        return {pid for pid, (_, name) in table.items() if name in names}
    return _ask(["pgrep", *(w for w in rest if w not in ("-e", "--echo"))])


def _remote(code: str, start: int) -> bool:
    """Is this place inside what an ssh hands to the other machine: its open quote or its heredoc?"""
    at = max((m.start() for m in re.finditer(r"\bssh\b", code[:start])), default=-1)
    if at < 0:
        return False
    between = code[at:start]
    doc = _HEREDOC.search(between.split("\n")[0])
    if doc and not re.search(rf"^\t*{re.escape(doc.group(2))}$", between, re.M):
        return True
    return between.count("'") % 2 == 1 or between.count('"') % 2 == 1


def _kill_calls(cmd: str) -> list[tuple[str, list[str], list[str]]]:
    """Each kill in the command: the verb, its words, and the pgrep it takes its PIDs from."""
    code, calls = code_view(cmd), []
    for m in _KILL.finditer(code):
        start = m.start()
        if len(calls) == _MAX_KILLS:
            break
        if not _BEFORE_KILL.search(code[max(0, start - 200):start]):
            continue
        if _remote(code, start):
            continue  # another machine's processes
        text = cmd[start:start + len(_segment(code, start))]
        lookup = []
        if m.group() == "kill" and "$(" in text:
            text = text.split("$(")[0]
            sub = _PGREP_SUB.match(cmd, start + len(text))
            try:
                lookup = [sub.group(1), *shlex.split(re.sub(r"\s\d?>\s*\S+\s*$", "", sub.group(2)))] if sub else []
            except ValueError:
                lookup = []
        text = re.sub(r"\s\d?>.*", "", text, flags=re.S)
        try:
            words = shlex.split(text)[1:]
        except ValueError:
            words = [w.strip("'\"") for w in text.split()[1:]]  # the closing quote of `bash -c '...'`
        calls.append((m.group(), words, lookup))
    return calls


def session_kills(cmd: str, table: dict[int, tuple[int, str]] | None = None,
                  me: int | None = None) -> list[str]:
    """The Claude sessions, other than this one and its own, that this command would end."""
    if "kill" not in cmd or len(cmd) > MAX_SCAN:
        return []
    calls = _kill_calls(cmd)
    if not calls:
        return []
    table = _processes() if table is None else table
    mine = next((p for p in _under(os.getpid() if me is None else me, table)
                 if table[p][1] == "claude"), None)
    doomed = set()
    for verb, words, lookup in calls:
        doomed |= _targets(verb, words, table)
        if lookup and _split_signal(words)[0] not in _HARMLESS:
            doomed |= _ask(lookup)
    hit = []
    for pid, (_, name) in table.items():
        if name == "claude":
            line = _under(pid, table)
            if mine not in line and doomed.intersection(line):
                hit.append(pid)
    if not hit:
        return []
    names = []
    for pid in sorted(hit):
        try:
            names.append(f"{pid} in {os.readlink(f'/proc/{pid}/cwd')}")
        except OSError:
            names.append(str(pid))
    return [f"session-kill {','.join(map(str, sorted(hit)))}: this ends {len(hit)} other Claude "
            f"session(s): {'; '.join(names)}. First message each one (ListAgents, SendMessage) to save "
            "its work and stop, and wait for its answer, unless William named these sessions himself."]


def _advice(problem: str) -> bool:
    return _rule(problem).split(" ")[0] in ADVICE


def _rule(problem: str) -> str:
    return problem.split(":", 1)[0]


def _warned(session: str) -> set[str]:
    try:
        return set(json.loads((STATE / f"{session}.json").read_text()).get("warned", []))
    except (OSError, ValueError, AttributeError):
        return set()


def _mark(session: str, rules: set[str]) -> bool:
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        tmp = STATE / f".{session}.{os.getpid()}"
        tmp.write_text(json.dumps({"warned": sorted(rules)}))
        os.replace(tmp, STATE / f"{session}.json")
        return True
    except OSError:
        return False


def decide(data: dict) -> list[str]:
    """The reasons to refuse this call (empty = let it run). Records the advice it gives."""
    if data.get("tool_name", "Bash") != "Bash":
        return []
    inp = data.get("tool_input") or {}
    cmd = str(inp.get("command") or "")
    found = problems(cmd, inp.get("run_in_background") is True)
    try:
        found += session_kills(cmd)
    except Exception:  # noqa: BLE001 - a crash here would switch the other rules off with it
        pass
    hard = [p for p in found if not _advice(p)]
    if hard:
        return hard  # fix these first; advice waits for a call that would otherwise run
    advice = [p for p in found if _advice(p)]
    session = re.sub(r"[^\w-]", "", str(data.get("session_id") or ""))[:80] or "no-session"
    warned = _warned(session)
    new = [p for p in advice if _rule(p) not in warned]
    # Mark before refusing: if the mark can't be written, the advice could repeat forever.
    if new and _mark(session, warned | {_rule(p) for p in new}):
        return [p + " (advice: shown once; retry to run it as is)" for p in new]
    return []


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    if not isinstance(data, dict):
        return 0
    found = decide(data)
    if not found:
        return 0
    print("stall-guard: " + " | ".join(found), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
