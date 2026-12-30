#!/usr/bin/env python3
"""The approval desk: shows a pull request to `just approve` and posts what William's key signed. See docs/regent.md.

It runs in agent's account, because bill has no Gitea login on dma64. It does two things and nothing else:
show a PR, and post a comment that is one signed approval of that PR's current commit. It can't merge, push or approve
in its own name. A request is a file NAME.regent-ask in the mail folder; the answer is NAME.json in the desk folder.
"""

import fcntl
import hashlib
import importlib.util
import json
import os
import re
import stat
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
IN = Path(os.getenv("REGENT_DESK_IN") or "/srv/qf-mail/to-agent")
OUT = Path(os.getenv("REGENT_DESK_OUT") or "/srv/agent-outbox/desk")
MAX_ASK = 8192
MAX_DIFF = 2_000_000
STALE = 120     # an ask nobody picked up in this time is dropped; an answer is deleted after it
NAME = re.compile(r"[0-9a-f]{32}")
REPO = re.compile(r"bill/[A-Za-z0-9_.-]+")


class Refused(Exception):
    """Fixed text that may be shown to the caller."""


def load(name, folder):
    """A module from beside this file once installed, else from its place in the repo."""
    path = HERE / f"{name}.py"
    if not path.exists():
        path = HERE.parent / folder / f"{name}.py"
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


regent, bot, cli = load("regent", "qf_merge"), load("qf_merge", "qf_merge"), load("gitea_pr", ".")


def getter(credential):
    def get(path, missing=False):
        code, data = bot.http(credential, "GET", path)
        if code == 404 and missing:
            return None
        if code == 404:
            raise Refused("Gitea has no such pull request, or the desk's account can't see that project.")
        if code != 200:
            raise Refused(f"Gitea answered with error {code}.")
        return data
    return get


def state(pr):
    """What must stay the same while a PR is read: another base or commit gives another diff, also if it's put back."""
    return pr["head"]["sha"], pr["base"]["ref"], pr.get("merge_base"), pr.get("updated_at")


def show(credential, repo, number):
    get, root = getter(credential), f"/repos/{repo}"
    pr = get(f"{root}/pulls/{number}")
    head = pr["head"]["sha"]
    diff = get(f"{root}/pulls/{number}.diff")
    diff = diff.get("message") if isinstance(diff, dict) else None
    if not isinstance(diff, str):
        raise Refused("Gitea gave no readable diff.")
    files = [{"name": row["filename"], "was": row.get("previous_filename") or "", "status": row.get("status") or "",
              "added": row.get("additions", 0), "removed": row.get("deletions", 0)}
             for row in bot.pages(get, f"{root}/pulls/{number}/files")]
    if (pr.get("changed_files") or 0) > len(files):
        raise Refused("It changes more files than Gitea lists. Read it on the web page.")
    if state(get(f"{root}/pulls/{number}")) != state(pr):
        raise Refused("The pull request changed while it was being read. Try again.")
    return {
        "repo": repo, "pr": number,
        "title": pr["title"], "author": pr["user"]["login"], "body": pr.get("body") or "", "url": pr["html_url"],
        "open": pr["state"] == "open", "merged": bool(pr.get("merged")), "parked": bot.parked(pr) or "",
        "mergeable": pr.get("mergeable") is True, "head": head, "base": pr["base"]["ref"],
        "fork": (pr["head"].get("repo") or {}).get("full_name") != repo,
        "tier": bot.tier(get, root, pr["base"]["ref"]), "checks": bot.head_statuses(get, root, head), "files": files,
        "diff": diff[:MAX_DIFF], "diff_cut": len(diff) > MAX_DIFF}


def post(credential, repo, number, comment):
    """Post one signed approval. Anything else, also one word more, is refused."""
    if not isinstance(comment, str) or len(comment) > regent.MAX_COMMENT:
        raise Refused("That isn't a signed approval.")
    found = regent.STATEMENT.match(comment)
    try:
        if not found or not regent.touched(comment[found.end():]):
            raise Refused("That isn't a signed approval.")
    except regent.Invalid:
        raise Refused("That isn't a signed approval.") from None
    if (found["repo"], found["pr"]) != (repo, str(number)):
        raise Refused("That approval is for another pull request.")
    root = f"/repos/{repo}"
    pr = getter(credential)(f"{root}/pulls/{number}")
    if (pr["head"]["sha"], pr["base"]["ref"], pr["state"]) != (found["head"], found["base"], "open"):
        raise Refused("The pull request got a new commit after you read it, or was closed or moved. Nothing was posted.")
    code, _ = bot.http(credential, "POST", f"{root}/pulls/{number}/reviews", {"body": comment, "event": "COMMENT"})
    if code != 200:
        raise Refused(f"Gitea didn't take the approval (error {code}).")
    return {"posted": True}


def answer(ask):
    repo, number = ask.get("repo"), ask.get("pr")
    if not isinstance(repo, str) or not REPO.fullmatch(repo) or repo[5:] in (".", ".."):
        raise Refused("The project must be one of bill's, as bill/NAME.")
    if type(number) is not int or not 0 < number < 10**9:
        raise Refused("The pull request must be a number.")
    credential = cli.resolve_token(bot.URL)
    if ask.get("do") == "show":
        return show(credential, repo, number)
    if ask.get("do") == "post":
        return post(credential, repo, number, ask.get("comment"))
    raise Refused("The desk doesn't know that request.")


def read(path):
    """The request, or None when it isn't one: only a small plain file from the mail folder's owner counts."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != IN.stat().st_uid or info.st_size > MAX_ASK
            or time.time() - info.st_mtime > STALE):
        os.close(fd)
        return None
    with os.fdopen(fd, "rb") as stream:
        try:
            ask = json.loads(stream.read(MAX_ASK + 1))
        except ValueError:
            return None
    return ask if isinstance(ask, dict) else None


def write(name, text):
    part = OUT / f".{name}.tmp"
    part.unlink(missing_ok=True)
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        os.fchmod(fd, 0o640)    # bill reads it through the folder's group
        stream.write(text)
    part.replace(OUT / name)


def one_round():
    for path in sorted(IN.glob("*.regent-ask")):
        ask = read(path)
        try:
            path.unlink(missing_ok=True)
        except OSError:     # a folder with that name must not stop the desk
            continue
        if ask is None or not NAME.fullmatch(path.stem):
            print(f"dropped {path.name[:50]!r}", flush=True)
            continue
        try:
            reply = answer(ask)
        except Refused as why:
            reply = {"error": str(why)}
        except Exception as error:    # its text could hold the credential
            reply = {"error": f"The desk failed ({type(error).__name__})."}
        write(f"{path.stem}.json", json.dumps(reply))
        said = reply.get("error") or "ok"
        print(f"{ask.get('do')!s:.10} {ask.get('repo')!s:.60} {ask.get('pr')!s:.10}: {said}", flush=True)
    for old in OUT.glob("*.json"):
        if time.time() - old.stat().st_mtime > STALE:
            old.unlink(missing_ok=True)


def version():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]


def main():
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    os.umask(0o027)
    OUT.mkdir(exist_ok=True)    # takes bill's group from its parent. No chmod: agent isn't in that group, so it would drop it
    with (OUT / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another desk is running.")
            return 1
        print(f"desk {version()} open: {IN} -> {OUT}", flush=True)
        while True:
            write("alive", version())
            one_round()
            time.sleep(0.5)


if __name__ == "__main__":
    raise SystemExit(main())
