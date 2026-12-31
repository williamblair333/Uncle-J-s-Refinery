#!/usr/bin/env python3
# approve - show a pull request and approve it with one touch of the security key
"""just approve REPO NUMBER: read a pull request, approve it with one touch of the security key. See docs/regent.md.

It shows the pull request, waits for the touch, which is the yes, and has the signed approval posted. The merge bot does
the rest.
"""

import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import textwrap
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
IN = Path(os.getenv("REGENT_DESK_IN") or "/srv/qf-mail/to-agent")
OUT = Path(os.getenv("REGENT_DESK_OUT") or "/srv/agent-outbox/desk")
VERSION = "1.1"
WAIT = float(os.getenv("REGENT_DESK_SECONDS") or 60)
BODY_LINES = 25


class Stop(Exception):
    """Why it goes no further, in words for William."""


def load_sign():
    os.environ.setdefault("REGENT_TOUCH_SECONDS", "60")
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("regent_sign", HERE / "sign.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def plain(text):
    """Text from a pull request, safe to print: a hidden or control character shows as its number."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")
                   else f"<U+{ord(c):04X}>" for c in str(text).replace("\r\n", "\n"))


def line(text):
    return " ".join(plain(text).split())


def desk_version():
    """The running desk's version. It writes it again every half second, but one slow answer from Gitea can take a while."""
    try:
        if time.time() - (OUT / "alive").stat().st_mtime < 90:
            return (OUT / "alive").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    raise Stop("The desk that reads and posts for you isn't running (docs/regent.md, The desk). "
               "Nothing was approved. The web page still works.")


def check():
    """Is everything there that an approval needs? Changes nothing."""
    keys = load_sign().KEYS
    names = sorted(path.stem for path in keys.glob("*.pub"))
    print(f"keys: {', '.join(names) or 'none, see docs/regent.md, Install'} (in {keys})")
    version = desk_version()
    ours = hashlib.sha256((HERE / "desk.py").read_bytes()).hexdigest()[:12]
    print(f"desk: running, version {line(version)}")
    if version != ours:
        print(f"      this checkout has version {ours}: run install-desk.sh again as the desk's user")
    return 0 if names and version == ours else 1


def ask_desk(**ask):
    desk_version()
    name = secrets.token_hex(16)
    part = IN / f".{name}.tmp"
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        os.fchmod(fd, 0o660)    # the desk reads it through the folder's group
        json.dump(ask, stream)
    asked = IN / f"{name}.regent-ask"
    part.replace(asked)
    end = time.monotonic() + WAIT
    try:
        while time.monotonic() < end:
            with contextlib.suppress(FileNotFoundError):
                reply = json.loads((OUT / f"{name}.json").read_text(encoding="utf-8"))
                if "error" in reply:
                    raise Stop(plain(reply["error"]))
                return reply
            time.sleep(0.2)
    finally:
        with contextlib.suppress(OSError):
            asked.unlink()
    if ask["do"] == "post":
        raise Stop("The desk didn't answer in time, so it isn't known if the approval was posted. Look at the pull "
                   "request's page before you try again.")
    raise Stop("The desk didn't answer in time. Nothing was approved.")


def checks(found):
    if not found:
        return "none reported"
    bad = [f"{line(name)}: {line(state)}" for name, state in sorted(found.items()) if state != "success"]
    return "; ".join(bad) if bad else f"all {len(found)} passed"


def summary(repo, number, pr):
    print(f"\n{repo} #{number}: {line(pr['title'])}\n"
          f"  by {line(pr['author'])}, into {line(pr['base'])}, commit {pr['head'][:12]}\n"
          f"  checks: {checks(pr['checks'])}\n  page: {line(pr['url'])}/files  (or add --diff to read the change here)\n")
    body = plain(pr["body"]).strip().splitlines()
    for row in body[:BODY_LINES]:
        print(textwrap.fill(row, 110, initial_indent="  | ", subsequent_indent="  | ", replace_whitespace=False)
              or "  |")
    if len(body) > BODY_LINES:
        print(f"  | ... {len(body) - BODY_LINES} more lines on the page")
    if pr["diff_cut"]:
        print("\n  THE CHANGE IS TOO LONG TO SHOW WHOLE HERE: --diff shows only its first part. Read it on the page.")
    print(f"\n  {len(pr['files'])} file{'s' * (len(pr['files']) != 1)}:")
    for row in pr["files"]:
        was = f" (was {line(row['was'])})" if row["was"] and row["was"] != row["name"] else ""
        print(f"  {'+' + str(row['added']):>6} {'-' + str(row['removed']):>6}  {line(row['name'])}{was}")
    print()


def protected_files(pr, protected):
    return sorted({name for row in pr["files"] for name in (row["name"], row["was"])
                   if name and f"{name}/".startswith(protected)})


def why_not(repo, number, pr, protected):
    """Why a touch can't get this one merged, or None."""
    if pr["merged"]:
        return "It's merged already."
    if not pr["open"]:
        return "It's closed."
    if pr["parked"]:
        return f"It's on hold ({line(pr['parked'])}), so the merge bot leaves it alone."
    if pr["fork"]:
        return "It comes from a copy of the project (a fork), which the merge bot never merges. Use the web page."
    if not pr["mergeable"]:
        return "It has conflicts, or Gitea is still working that out. Try again in a minute, else its author must fix it."
    if pr["base"] != pr.get("default", pr["base"]):     # a desk from before 2027 doesn't say
        return f"It goes into {line(pr['base'])}, not into {line(pr['default'])}, so the merge bot leaves it alone."
    if touched := protected_files(pr, protected):
        return (f"It changes protected files ({', '.join(map(line, touched))}). A touch isn't enough for those.\n"
                f"Approve it on the page above, then run:\n\n  bash ~/qfbg {repo} {number} --head {pr['head']}")
    if pr["tier"] != "critical":
        return "It doesn't need you: in this project the merge bot merges on its own once the checks pass."
    return None


LESS = "/usr/bin/less"


def read_diff(pr):
    """The whole change in less, which shows control characters instead of obeying them."""
    note = "THE CHANGE IS TOO LONG: THIS IS ONLY ITS FIRST PART. Read the rest on the page.\n" if pr["diff_cut"] else ""
    text = note + plain(pr["diff"]) + "\n" + note
    sys.stdout.flush()
    if not os.path.exists(LESS):
        print(text)     # safe without less too: plain() has already made the control characters visible
        return
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix="regent-", suffix=".diff") as file:
        file.write(text)
        file.flush()
        subprocess.run([LESS, "--", file.name], check=False,
                       env={"PATH": "/usr/bin:/bin", "TERM": os.getenv("TERM", "dumb"), "LANG": "C.UTF-8",
                            "LESSSECURE": "1", "LESSHISTFILE": "-"})


def run(args):
    if not args.dry_run and not sys.stdin.isatty():
        raise Stop("Run it yourself in a terminal: you have to see what you approve before your key blinks.")
    repo = args.repo if "/" in args.repo else f"bill/{args.repo}"
    pr = ask_desk(do="show", repo=repo, pr=args.pr)
    if (pr.get("repo"), pr.get("pr")) != (repo, args.pr) or not re.fullmatch("[0-9a-f]{40,64}", str(pr.get("head"))):
        raise Stop("The desk answered about something else. Nothing was approved.")
    summary(repo, args.pr, pr)
    sign = load_sign()
    if why := why_not(repo, args.pr, pr, sign.PROTECTED):
        raise Stop(why)
    if args.diff:
        read_diff(pr)
    if args.dry_run:
        print("Dry run: here your key would blink. Nothing was approved.")
        return 0
    code, comment, _ = sign.signed(repo, args.pr, pr["head"], pr["base"], refuse="Ctrl-C = stop, nothing is approved.")
    if code:
        return code
    try:
        ask_desk(do="post", repo=repo, pr=args.pr, comment=comment)
        waits = "in about 5 minutes" if pr["checks"] else "in about 20 minutes, because this project has no checks"
        if any(state != "success" for state in pr["checks"].values()):
            waits = "once its checks pass. Your approval counts for an hour"
        print(f"\nApproved. You get a Telegram message that names it, and the merge bot merges it {waits}.\n"
              f"To stop it: request changes on {line(pr['url'])}/files")
    except KeyboardInterrupt:
        raise Stop("\nStopped while it was being posted. It may be approved: look at the pull request's page.") from None
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="just approve", description=__doc__.splitlines()[0])
    parser.add_argument("repo", nargs="?", help="the project, such as autark")
    parser.add_argument("pr", nargs="?", type=int, help="the pull request's number")
    parser.add_argument("-d", "--diff", action="store_true", help="read the whole change first, then your key blinks")
    parser.add_argument("--dry-run", action="store_true", help="show the pull request, no blink, approve nothing")
    parser.add_argument("--check", action="store_true", help="say if the keys and the desk are there; changes nothing")
    parser.add_argument("--version", action="version", version=f"approve {VERSION}")
    args = parser.parse_args(argv)
    if not args.check and args.pr is None:
        parser.error("name the project and the number: just approve autark 260")
    try:
        return check() if args.check else run(args)
    except Stop as why:
        print(why)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Nothing was approved.")
        return 1
    except OSError as error:
        print(f"It didn't work ({type(error).__name__}: {error.strerror}). See docs/regent.md, The desk.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
