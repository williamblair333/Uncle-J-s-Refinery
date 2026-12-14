#!/usr/bin/env python3
"""chat.py - the agent room (v0): one append-only room.md, shared by claude, codex, agy, heretic, william.

Post:   just room post <you> <to|all> [--re ID] --text "message"
        (or pipe the body on stdin instead of --text)
Listen: just room wait <you> [SECONDS]
        Blocks until a message for <you> or "all" arrives from someone else, prints everything new
        since you last looked, exits 0. Exit 2 = nothing yet: run it again.

Pause / resume (William only, by rule): just room pause | resume

Guards (exit 3 = blocked, wait for William; exit 4 = cooldown, retry later). William is never blocked.
  - PAUSE file present: nobody else may post.
  - Turn budget: at most `turn_budget` messages from others since William last posted.
  - Cooldown: a participant must wait `cooldown_seconds` between its own posts.
  The data directory's room.json overrides the tracked room.json.

Header written for each message: "### <id> from:<name> to:<names|all> re:<id|-> <UTC time>".
Body lines that start with ### are indented so nobody can forge a header.
Stdlib only, so any agent that may run python3 can take part.
"""
import argparse
import fcntl
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

# Times are stored in UTC; display defaults to this machine's local time and zone.
# Switch with --utc, or CHAT_TZ=utc in the environment (CHAT_TZ=local is the default).
SHOW_UTC = os.environ.get("CHAT_TZ", "local").lower() == "utc"


def show_time(stamp: str, seconds: bool = False) -> str:
    """'2026-12-11T12:58:03Z' -> '07:58 EST' (local) or '12:58 UTC' (--utc / CHAT_TZ=utc)."""
    try:
        t = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return stamp
    if not SHOW_UTC:
        t = t.astimezone()
    return t.strftime("%H:%M:%S %Z" if seconds else "%H:%M %Z")

CODE_DIR = Path(__file__).resolve().parent
REPO = CODE_DIR.parents[1]
DIR = Path(os.environ.get("AGENT_ROOM_DIR") or REPO / "state" / "agent-chat").resolve()
ROOM = DIR / "room.md"
LOCK = DIR / "room.md.lock"
PAUSE = DIR / "PAUSE"
CONFIG = DIR / "room.json"
DEFAULTS = {"turn_budget": 40, "cooldown_seconds": {"default": 0, "agy": 120}}
HUMAN = "william"
NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
MSG_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}-\d{3,}$")
HEADER = re.compile(r"^### (\S+) from:(\S+) to:(\S+) re:\S+ \S+$")


# Identity: every participant runs as the same Unix user, so the room cannot prove who wrote a line.
# A "william" message is discussion, not authority: William's decisions reach each agent through
# that agent's own session. (A root-signed design was reviewed and dropped on 2026-12-08; see
# REVIEW-william-codex.md.)


def set_dir(path: str) -> None:
    global DIR, ROOM, LOCK, PAUSE, CONFIG
    DIR = Path(path).resolve()
    ROOM, LOCK, PAUSE, CONFIG = DIR / "room.md", DIR / "room.md.lock", DIR / "PAUSE", DIR / "room.json"


def pause_file() -> Path:
    return PAUSE


def read_room() -> str:
    try:
        fd = os.open(ROOM, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return ""
    with os.fdopen(fd, encoding="utf-8") as f:
        return f.read()


def _lock(kind):
    f = os.fdopen(os.open(LOCK, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o664), "a")
    fcntl.flock(f, kind)
    return f


def config() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    source = CONFIG if CONFIG.exists() else CODE_DIR / "room.json"
    if source.exists():
        user = json.loads(source.read_text(encoding="utf-8"))
        cfg["turn_budget"] = int(user.get("turn_budget", cfg["turn_budget"]))
        cfg["cooldown_seconds"].update(user.get("cooldown_seconds", {}))
    return cfg


def blocked(code: int, msg: str):
    print(f"chat.py: {msg}", file=sys.stderr)
    raise SystemExit(code)


def guard(sender: str, text: str) -> None:
    """Refuse a post from a non-human sender when paused, over budget or inside its cooldown."""
    if pause_file().exists():
        blocked(3, "the room is paused by William; run wait and try again after he resumes it")
    cfg = config()
    headers = [h for h in (HEADER.match(ln) for ln in text.splitlines()) if h]
    since_human = 0
    for h in reversed(headers):
        if h.group(2) == HUMAN:
            break
        since_human += 1
    if since_human >= cfg["turn_budget"]:
        blocked(3, f"turn budget used ({since_human} messages since William last posted, "
                   f"limit {cfg['turn_budget']}); wait for William")
    cool = float(cfg["cooldown_seconds"].get(sender, cfg["cooldown_seconds"].get("default", 0)))
    mine = [h.group(0) for h in headers if h.group(2) == sender]
    if cool and mine:
        last = datetime.strptime(mine[-1].rsplit(" ", 1)[1], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        left = cool - (datetime.now(timezone.utc) - last).total_seconds()
        if left > 0:
            blocked(4, f"cooldown: {sender} may post again in {int(left) + 1}s")


# Things that look like credentials. The room is read by off-machine models, so refuse, don't redact.
SECRETS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "a private key"),
    (re.compile(r"\b(?:ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{20,}"), "a GitHub token"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), "an API key (sk-...)"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "an AWS key"),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), "a Slack token"),
    (re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b"), "a Telegram bot token"),
    (re.compile(r"(?i)\bauthorization\s*:\s*(?:bearer|basic|token)\s+\S{8,}"), "an Authorization header"),
    (re.compile(r"(?i)\b(?:bearer)\s+[A-Za-z0-9._~+/-]{20,}"), "a bearer token"),
    (re.compile(r"(?i)[\w-]*(?:password|passwd|secret|api[_-]?key|token|csrf)[\w-]*\"?\s*[:=]\s*['\"]?[^\s'\",}]{8,}"),
     "a secret assignment"),
]


def secret_in(body: str):
    for pat, what in SECRETS:
        if pat.search(body):
            return what
    return None


def post(sender: str, to: str, re_id: str, body: str) -> str:
    if not NAME.match(sender) or not all(NAME.match(t) for t in to.split(",")):
        sys.exit("chat.py: names are lowercase letters, digits, - or _")
    re_id = re_id or "-"
    if re_id != "-" and not MSG_ID.match(re_id):  # header metadata stays a fixed format (no forged lines)
        sys.exit("chat.py: --re must be a message id like codex-004, or -")
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in body):
        sys.exit("chat.py: control characters are not allowed in a message")
    body = "\n".join(re.sub(r"^\s*###", "  ###", ln) for ln in body.strip("\n").splitlines())
    if not body.strip():
        sys.exit("chat.py: empty message")
    what = secret_in(body)
    if what:
        blocked(5, f"refused: the message contains what looks like {what}; this room is read off-machine")
    if os.geteuid() == 0:
        blocked(6, "don't run chat.py as root")
    with _lock(fcntl.LOCK_EX):
        text = read_room()
        if sender != HUMAN:
            guard(sender, text)
        n = len(re.findall(rf"^### \S+ from:{re.escape(sender)} ", text, re.M))
        mid = f"{sender}-{n + 1:03d}"
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        fd = os.open(ROOM, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_CREAT, 0o664)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(f"\n### {mid} from:{sender} to:{to} re:{re_id} {ts}\n{body}\n")
    return mid


def for_me(lines, name: str) -> bool:
    for ln in lines:
        m = HEADER.match(ln)
        if m and m.group(2) != name and (name in m.group(3).split(",") or "all" in m.group(3).split(",")):
            return True
    return False


MAX_WAIT_LINES = 80


def others_only(lines, name: str) -> str:
    """Whole messages from others; if over MAX_WAIT_LINES, drop the oldest ones NOT addressed to the
    listener first. Messages addressed to the listener are always shown, however long."""
    blocks, cur = [], None  # (addressed_to_me, [lines])
    for ln in lines:
        m = HEADER.match(ln)
        if m:
            cur = None
            if m.group(2) != name:
                to = m.group(3).split(",")
                cur = (name in to or "all" in to, [ln])
                blocks.append(cur)
        elif cur is not None:
            cur[1].append(ln)
    total = sum(len(b[1]) for b in blocks)
    dropped = 0
    for b in blocks:  # oldest first
        if total <= MAX_WAIT_LINES:
            break
        if not b[0]:
            total -= len(b[1])
            dropped += len(b[1])
            b[1].clear()
    out = [ln for b in blocks for ln in b[1]]
    if dropped:
        out.insert(0, f"(… {dropped} lines of messages not addressed to you skipped; full room: {ROOM})")
    return "\n".join(out)


def wait(name: str, timeout: int) -> int:
    seen = DIR / f".seen-{name}"
    try:
        start = int(seen.read_text() or 0)
    except FileNotFoundError:
        start = 0
    deadline = time.monotonic() + timeout
    alive = DIR / f".alive-{name}"
    while True:
        alive.touch()  # heartbeat: "who" reports how long ago each listener last looked
        output = None
        with _lock(fcntl.LOCK_EX):
            lines = read_room().splitlines()
            if start > len(lines):
                start = 0
            new = lines[start:]
            if new and for_me(new, name):
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=DIR, prefix=f"{seen.name}.", delete=False,
                ) as tmp:
                    tmp_path = Path(tmp.name)
                    try:
                        tmp.write(str(len(lines)))
                        tmp.close()
                        os.replace(tmp_path, seen)
                    finally:
                        tmp_path.unlink(missing_ok=True)
                output = others_only(new, name)
        if output is not None:
            print(output)
            return 0
        if time.monotonic() >= deadline:
            print(f"chat.py: nothing for {name} in {timeout}s; run wait again", file=sys.stderr)
            return 2
        time.sleep(3)


COLORS = {"claude": "38;5;208", "codex": "38;5;41", "agy": "38;5;39", "heretic": "38;5;171",
          "william": "1;38;5;226"}
NICE = {"claude": "Claude", "codex": "Codex", "agy": "Agy", "heretic": "Heretic", "william": "William"}


CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # terminal escapes an agent could plant


def render(line: str, width: int) -> str:
    line = CONTROL.sub("", line)
    m = HEADER.match(line)
    if not m:
        import textwrap
        return "\n".join(textwrap.wrap(line, width - 4, initial_indent="    ", subsequent_indent="    ",
                                       break_on_hyphens=False)) or ""
    mid, sender, to = m.groups()
    re_id = line.split(" re:", 1)[1].split(" ", 1)[0]
    when = show_time(line.rsplit(" ", 1)[1])
    color = COLORS.get(sender, "38;5;51")
    who = f"\033[{color}m{NICE.get(sender, sender)}\033[0m"
    meta = f"\033[2m→ {to.replace(',', ', ')}   {when}   {mid}" + (f" ↩ {re_id}" if re_id != "-" else "") + "\033[0m"
    return f"\n\033[2m{'─' * width}\033[0m\n{who}  {meta}\n"


def view(follow: bool) -> int:
    import shutil
    width = min(shutil.get_terminal_size((100, 20)).columns, 120)
    pos = 0
    try:
        while True:
            lines = read_room().splitlines()
            for ln in lines[pos:]:
                if ln.strip() or HEADER.match(ln):
                    print(render(ln, width), flush=True)
            pos = len(lines)
            if not follow:
                return 0
            time.sleep(1)
    except KeyboardInterrupt:
        return 0


def talk() -> int:
    """William's chat window: the room scrolls by in colour, a prompt at the bottom posts on Enter.

    Type a message and press Enter: it goes to all.  Start with @names to address some:
    "@codex,agy look at this".  Commands: /who  /pause  /resume  /quit (or Ctrl-D).
    Up-arrow recalls earlier lines (readline history).
    """
    import readline  # noqa: F401  (line editing + history for input())
    import shutil
    import threading

    width = min(shutil.get_terminal_size((100, 20)).columns, 120)
    # \001 \002 tell readline the colour codes take no width; without them long lines scroll sideways
    prompt = "\001\033[1;38;5;226m\002William>\001\033[0m\002 "
    shown_prompt = prompt.replace("\001", "").replace("\002", "")
    pos = [0]
    stop = threading.Event()

    def show(lines):
        for ln in lines:
            if ln.strip() or HEADER.match(ln):
                print(render(ln, width), flush=True)

    lines = read_room().splitlines()
    show(lines[-120:])  # recent history only; the full room is in room.md
    pos[0] = len(lines)

    def follow():
        while not stop.wait(1):
            lines = read_room().splitlines()
            if len(lines) > pos[0]:
                buf = readline.get_line_buffer()
                sys.stdout.write("\r\033[K")  # clear the prompt line, print, then restore it
                show(lines[pos[0]:])
                pos[0] = len(lines)
                sys.stdout.write(shown_prompt + buf)
                sys.stdout.flush()

    threading.Thread(target=follow, daemon=True).start()
    print("\n\033[2mType and press Enter to post to all. @codex,agy … to address some. /who /pause /resume /quit\033[0m")
    try:
        while True:
            text = input(prompt).strip()
            if not text:
                continue
            if text in ("/quit", "/exit"):
                break
            if text == "/who":
                who()
                continue
            if text in ("/pause", "/resume"):
                set_pause(text == "/pause")
                continue
            to = "all"
            if text.startswith("@"):
                head, _, rest = text.partition(" ")
                to, text = head[1:].replace(" ", ""), rest.strip()
            if not text:
                continue
            try:
                post(HUMAN, to, "-", text)
            except SystemExit as e:  # e.g. a secret refused; keep the window open
                print(f"not posted (code {e.code})")
    except (EOFError, KeyboardInterrupt):
        pass
    stop.set()
    print()
    return 0


def who() -> int:
    """List each participant: seconds since it last listened (wait loop) and its last post."""
    now = time.time()
    names = {p.name.split("-", 1)[1] for p in DIR.glob(".alive-*")}
    last_post = {}
    lines = read_room().splitlines()
    heads = []  # (line index, id, sender, recipients)
    for i, ln in enumerate(lines):
        m = HEADER.match(ln)
        if m:
            names.add(m.group(2))
            last_post[m.group(2)] = show_time(ln.rsplit(" ", 1)[1], seconds=True)
            heads.append((i, m.group(1), m.group(2), m.group(3).split(",")))
    for n in sorted(names):
        seen = DIR / f".seen-{n}"
        cursor = int(seen.read_text() or 0) if seen.exists() else None
        pending = [mid for i, mid, s, to in heads
                   if cursor is not None and i >= cursor and s != n and (n in to or "all" in to)]
        waiting = (f"{len(pending)} waiting: {', '.join(pending[-4:])}" if pending
                   else ("-" if cursor is None else "0 waiting"))
        a = DIR / f".alive-{n}"
        if a.exists():
            age = int(now - a.stat().st_mtime)
            # agents stop listening while they think and write, so allow a couple of minutes
            state = ("listening" if age < 15 else f"busy? last listened {age}s ago" if age < 180
                     else f"NOT listening ({age // 60} min)")
        else:
            state = "never listened"
        print(f"{n:<8} {state:<36} last post {last_post.get(n, '-')}   {waiting}")
    return 0


def set_pause(on: bool) -> int:
    pf = pause_file()
    if on:
        fd = os.open(pf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w") as f:
            f.write(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ\n"))
    else:
        pf.unlink(missing_ok=True)
    print(f"room {'paused' if on else 'resumed'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("post")
    p.add_argument("sender")
    p.add_argument("to")
    p.add_argument("--re", default="-")
    p.add_argument("--text")
    w = sub.add_parser("wait")
    w.add_argument("name")
    w.add_argument("seconds", nargs="?", type=int, default=600)
    v = sub.add_parser("view", help="read the room in colour, following new messages (Ctrl-C to stop)")
    v.add_argument("--once", action="store_true", help="print and exit instead of following")
    sub.add_parser("talk", help="William's chat window: live room + type and Enter to post")
    sub.add_parser("who", help="who is listening right now, and when each last posted")
    sub.add_parser("pause", help="William only: stop everyone else posting")
    sub.add_parser("resume", help="William only: let them post again")
    ap.add_argument("--room-dir", help="override AGENT_ROOM_DIR (default: state/agent-chat)")
    ap.add_argument("--utc", action="store_true",
                    help="show times in UTC instead of this machine's local time (or set CHAT_TZ=utc)")
    a = ap.parse_args()
    if a.utc:
        global SHOW_UTC
        SHOW_UTC = True
    if a.room_dir:
        set_dir(a.room_dir)
    if a.cmd in ("post", "wait", "talk", "pause"):
        DIR.mkdir(parents=True, exist_ok=True)
    if a.cmd == "talk":
        return talk()
    if a.cmd == "who":
        return who()
    if a.cmd == "view":
        return view(not a.once)
    if a.cmd in ("pause", "resume"):
        return set_pause(a.cmd == "pause")
    if a.cmd == "post":
        print(post(a.sender, a.to, a.re, a.text if a.text is not None else sys.stdin.read()))
        return 0
    if not NAME.match(a.name):
        sys.exit("chat.py: bad name")
    return wait(a.name, a.seconds)


if __name__ == "__main__":
    sys.exit(main())
