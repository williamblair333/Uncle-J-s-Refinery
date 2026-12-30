#!/usr/bin/env python3
"""Daily chores for our Telegram bots, without the phone. Never prints a token.

  just telegram list                 the bots we know, and what uses each
  just telegram check [BOT]          does the token work, is the chat reachable, are messages stuck (exit 1 if not)
  just telegram chat-id BOT          who wrote to the bot lately; run it after sending the bot a message
  just telegram send BOT TEXT...     send a test message to the bot's chat
  just telegram set-token BOT        store a new token: typed hidden, tried first, then written

Bots are in config/telegram-bots.toml; more can go in ~/.config/uj-telegram/bots.toml. See docs/RUNBOOKS.md, Telegram bots.
"""
import argparse
import getpass
import http.client
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.telegram.org"
TOKEN = re.compile(r"[0-9]+:[A-Za-z0-9_-]+")
PILE = 20   # messages that may wait for a program that reads them every minute
KEYS = {"file", "token_key", "chat_key", "used_by", "poller", "after_new_token"}


class Problem(Exception):
    """Something to tell the user; its text never holds a token."""


def load_bots(paths):
    bots = {}
    for path in paths:
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as error:
            raise Problem(f"can't read {path}: {error}") from None
        for name, bot in data.items():
            if not isinstance(bot, dict) or set(bot) - KEYS or not {"file", "token_key"} <= set(bot):
                raise Problem(f"{path}: [{name}] needs file and token_key, and may have {', '.join(sorted(KEYS))}")
            if name in bots:
                raise Problem(f"{path}: [{name}] is already defined")
            bots[name] = {**bot, "file": ROOT / Path(bot["file"]).expanduser()}
    return bots


def line_of(key):
    return re.compile(rf"^([ \t]*(?:export[ \t]+)?{re.escape(key)}=)([^\r\n]*)", re.M)


def setting(bot, key):
    """One value from the bot's settings file; a later line wins, as in scripts/qf-alert.sh."""
    try:
        text = bot["file"].read_text(encoding="utf-8")
    except (OSError, ValueError) as error:
        raise Problem(f"can't read {bot['file']}: {getattr(error, 'strerror', None) or 'not text'}") from None
    found = line_of(key).findall(text)
    value = found[-1][1].strip() if found else ""
    quoted = re.match(r"""(["'])(.*?)\1""", value)
    return quoted[2] if quoted else re.split(r"\s+#", value)[0]


def token_of(bot):
    token = setting(bot, bot["token_key"])
    if not TOKEN.fullmatch(token):
        raise Problem(f"{bot['token_key']} in {bot['file']} is missing or isn't a bot token")
    return token


def chat_of(bot):
    chat = setting(bot, bot["chat_key"]) if "chat_key" in bot else ""
    if not chat:
        raise Problem("no chat is set for this bot; `chat-id` finds it")
    return chat


def call(token, method, **fields):
    request = urllib.request.Request(f"{API}/bot{token}/{method}", json.dumps(fields).encode(),
                                     {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            return json.load(answer)["result"]
    except urllib.error.HTTPError as error:
        try:
            why = json.load(error)["description"]
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
            why = "no reason given"
        raise Problem(f"Telegram refused {method}: {error.code} {why}".replace(token, "[token]")) from None
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as error:   # `from None`: a traceback would show the address
        raise Problem(f"no usable answer from Telegram for {method} ({type(error).__name__})") from None


def show_list(bots):
    for name, bot in bots.items():
        print(f"{name}: used by {bot.get('used_by', 'nobody we noted')}; {bot['token_key']} in {bot['file']}")
    return 0


def check(bots):
    bad = 0
    for name, bot in bots.items():
        try:
            token = token_of(bot)
            me = call(token, "getMe")
            hook = call(token, "getWebhookInfo")
            notes = [f"@{me.get('username')}"]
            if "chat_key" in bot:
                # "typing…" for a moment: unlike getChat it fails when he has blocked the bot.
                call(token, "sendChatAction", chat_id=chat_of(bot), action="typing")
                notes.append("chat reachable")
            waiting = hook.get("pending_update_count", 0)
            notes.append(f"{waiting} messages waiting")
            if waiting and hook.get("last_error_message"):
                raise Problem(f"{waiting} messages wait; the webhook's last error: {hook['last_error_message']}")
            if hook.get("url"):
                notes.append("a webhook is set")
                if "poller" in bot:
                    raise Problem(f"a webhook is set, so {bot['poller']} gets no messages")
            if "poller" in bot and waiting > PILE:
                raise Problem(f"{waiting} messages wait; is {bot['poller']} running?")
            print(f"OK    {name}: {', '.join(notes)}")
        except Problem as problem:
            bad = 1
            print(f"FAIL  {name}: {problem}")
    return bad


def chat_id(bot):
    if "poller" in bot:
        raise Problem(f"{bot['poller']} reads this bot's messages, and a second reader would cut it off. "
                      f"The chat it uses is {bot.get('chat_key')} in {bot['file']}")
    seen = {}
    for update in call(token_of(bot), "getUpdates"):   # without an offset, so the messages stay in the queue
        for part in update.values():
            chat = part.get("chat") if isinstance(part, dict) else None
            if chat:
                seen[chat["id"]] = chat.get("username") or chat.get("title") or chat.get("first_name") or "no name"
    if not seen:
        raise Problem("no messages yet. Open the bot in Telegram, press Start, send it a word, and run this again")
    for number, who in seen.items():
        print(f"{number}  {who}")
    return 0


def send(bot, text):
    call(token_of(bot), "sendMessage", chat_id=chat_of(bot), text=text)
    print("OK    sent")
    return 0


def set_token(bot, ask=getpass.getpass):
    if not sys.stdin.isatty():
        raise Problem("run this in your own terminal: the token is typed there, hidden")
    path = bot["file"].resolve()
    try:
        before = path.read_bytes()
        text = before.decode("utf-8")
        facts = path.stat()
        mode = stat.S_IMODE(facts.st_mode)
    except (OSError, ValueError) as error:
        raise Problem(f"can't read {path}: {getattr(error, 'strerror', None) or 'not text'}") from None
    pattern = line_of(bot["token_key"])
    if not pattern.search(text):
        raise Problem(f"{path} has no {bot['token_key']} line to replace")
    if facts.st_uid != os.geteuid():
        raise Problem(f"{path} belongs to another user; run this as its owner, without sudo")
    if mode & 0o077:
        raise Problem(f"other users can read {path}. First: chmod 600 {path}")
    old = setting(bot, bot["token_key"])
    new = ask("New token (hidden): ").strip()
    if not TOKEN.fullmatch(new):
        raise Problem("that isn't a bot token. Nothing was changed")
    if new == old:
        raise Problem("that's the token already in use. Nothing was changed")
    me = call(new, "getMe")
    if TOKEN.fullmatch(old) and old.split(":")[0] != new.split(":")[0]:
        raise Problem(f"that token belongs to another bot, @{me.get('username')}. Nothing was changed")
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")   # made with mode 600
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(pattern.sub(lambda match: match[1] + new, text).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        if path.read_bytes() != before:
            raise Problem(f"{path} changed meanwhile. Nothing was changed; run this again")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    print(f"OK    @{me.get('username')} answers to the new token, and {path} holds it")
    for step in bot.get("after_new_token", []):
        print(f"NEXT  {step}")
    return 0


def main(argv=None, config=None):
    parser = argparse.ArgumentParser(prog="just telegram", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("check").add_argument("bot", nargs="?")
    for command in ("chat-id", "set-token"):
        commands.add_parser(command).add_argument("bot")
    sender = commands.add_parser("send")
    sender.add_argument("bot")
    sender.add_argument("text", nargs="+")
    args = parser.parse_args(argv)
    try:
        bots = load_bots(config or [ROOT / "config/telegram-bots.toml", Path.home() / ".config/uj-telegram/bots.toml"])
        name = getattr(args, "bot", None)
        if name and name not in bots:
            raise Problem(f"no bot called {name}. Known: {', '.join(bots) or 'none'}")
        if args.command == "list":
            return show_list(bots)
        if args.command == "check":
            return check({name: bots[name]} if name else bots)
        if args.command == "chat-id":
            return chat_id(bots[name])
        if args.command == "send":
            return send(bots[name], " ".join(args.text))
        return set_token(bots[name])
    except Problem as problem:
        print(f"STOP: {problem}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
