"""William's own-login break-glass merge: `bash ~/qfbg <owner>/<repo> <N> [--head <sha>]`.

After X3 no stored credential can lift branch protection. Gitea 28.4.0 refuses every API merge of a PR that changes
protected_file_patterns with 405 "Changed protected files", even for the site admin with an approval on the head
(proven on the real image 12-19). So a protected-path PR merges only through docs/quality-framework/break_glass.py,
run by William with his own login:

1. Prompt on the terminal for bill's Gitea password and TOTP code.
2. Delete any qf-bg-* token an earlier run left alive (a SIGKILL skips step 5).
3. Mint qf-bg-<UTC stamp> with write:repository + read:user.
4. Run break_glass.main() in this process with that token (never env, argv, a file or git credential fill).
5. Finally delete the token with a fresh code and check that GET /user with it answers 401.

Run only through the pinned wrapper built by make_qfbg.py. It reads every pinned file once, checks its sha256, and
passes the verified bytes in PINNED, so nothing here loads code from the working tree.
"""
import argparse
import ctypes
import fcntl
import getpass
import os
from pathlib import Path
import pwd
import re
import signal
import sys
import time
import types
import warnings

BREAK_GLASS = "docs/quality-framework/break_glass.py"
QFMC = "scripts/qf_merge/qfmc.py"
PREFIX = "qf-bg-"
SCOPES = ["write:repository", "read:user"]
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
PR_SET_DUMPABLE = 4


def no_dump():
    """Agent sessions run as the same Unix user: with dumpable off they can't ptrace this process or read its memory
    through /proc/<pid>/mem, so the token stays in here."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE)")


def lock_path():
    return Path.home() / ".local/state/quality-framework/qfbg.lock"


def run_lock():
    """One qfbg at a time across all repos: the stale-token sweep deletes every qf-bg-* token, so a second run would
    delete the first one's live token mid-merge and its protection restore would fail (review 12-19)."""
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = open(path, "a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def interrupt(signum, frame):
    raise KeyboardInterrupt


def load(name, rel, pinned, root):
    """Compile a module from the pinned bytes the wrapper verified; never re-read the file."""
    if rel not in pinned:
        raise RuntimeError(rel + " is not pinned")
    module = types.ModuleType(name)
    module.__file__ = str(root / rel)
    sys.modules[name] = module
    exec(compile(pinned[rel], module.__file__, "exec"), module.__dict__)
    return module


def parse(argv):
    parser = argparse.ArgumentParser(prog="qfbg", description="William's own-login break-glass merge")
    parser.add_argument("repo", help="<owner>/<repo>")
    parser.add_argument("pr", type=int, help="pull request number")
    # Required: without it break_glass merges whatever head is current, and a push after William's Approve would land.
    parser.add_argument("--head", required=True,
                        help="the 40-hex head sha William approved; the merge is refused on any other")
    args = parser.parse_args(argv)
    if (not REPO_RE.fullmatch(args.repo) or any(part in (".", "..") for part in args.repo.split("/"))
            or args.pr <= 0 or not SHA_RE.fullmatch(args.head)):
        parser.error("usage: qfbg <owner>/<repo> <N> --head <40-hex sha>")
    return args


def login(q, tty):
    """Prompt, sweep stale qf-bg-* tokens, mint this run's token. One fresh TOTP code per basic-auth request."""
    user = "bill"   # qfmc.cleanup_session deletes under /users/bill/tokens; William's Gitea account is bill
    password = q.remember(getpass.getpass(user + " Gitea password: ", stream=tty))
    first = q.read_totp(tty, user + " TOTP code (6 digits; Enter if 2FA is off): ")
    auth = q.basic(user, password)
    state = {"first": first, "used_at": None}

    def code(what):
        if state["first"] is not None:   # the login code serves the first request
            value, state["first"] = state["first"], None
        elif not first:                   # 2FA off
            return None
        else:
            q.wait_new_window(tty, state["used_at"])
            value = q.read_totp(tty, f"{user} TOTP code to {what}: ")
            if not value:
                raise RuntimeError
        if value:
            state["used_at"] = time.time()
        return value or None

    base = f"/users/{user}/tokens"
    # A run killed by SIGKILL never reaches its finally: delete what earlier runs left alive before minting. Safe
    # only because the run lock (main) means no other qfbg is alive to own one of these.
    stale, page = [], 1
    while True:
        batch = q.api(auth, "GET", f"{base}?limit=50&page={page}", otp=code(f"list tokens (page {page})")) or []
        stale += [item for item in batch if item["name"].startswith(PREFIX)]
        if len(batch) < 50:
            break
        page += 1
    for item in stale:
        q.api(auth, "DELETE", f"{base}/{item['id']}", missing=True, otp=code("delete stale " + item["name"]))
        q.report("deleted stale token", item["name"])
    name = PREFIX + q.stamp()
    item = q.api(auth, "POST", base, {"name": name, "scopes": SCOPES}, otp=code("mint " + name))
    token = q.remember(item["sha1"])
    session = q.Session("token " + token, item["id"], name, auth)
    session.otp_used = bool(first)
    session.otp_at = state["used_at"]
    return session, token


def verify_gone(q, session):
    if session is None or session.id is None:
        return
    try:
        q.api(session.auth, "GET", "/user")
    except Exception as exc:   # a network error must still reach the WARN below, never a traceback
        if isinstance(exc, q.ApplyError) and str(exc) == "Gitea HTTP 401":
            q.report(f"token {session.name} gone: GET /user with it answers 401")
            return
    q.report(f"WARN token {session.name} may still be live; the next bash ~/qfbg deletes every qf-bg-* token first")


def main(argv, pinned, root):
    args = parse(argv)
    if pwd.getpwuid(os.getuid()).pw_name != "bill":
        print("qfbg: run as bill", file=sys.stderr)
        return 1
    q = load("qfmc", QFMC, pinned, root)
    bg = load("break_glass", BREAK_GLASS, pinned, root)
    return run(args, q, bg)


def run(args, q, bg):
    if not (callable(getattr(bg, "get_token", None)) and callable(getattr(bg, "main", None))):
        print("qfbg: break_glass.py has no get_token()/main(); rebuild qfbg for this version", file=sys.stderr)
        return 1
    no_dump()
    lock = run_lock()
    if lock is None:
        print("qfbg: another qfbg run is in progress; wait for it (its token sweep would kill this one's)",
              file=sys.stderr)
        return 1
    for signum in (signal.SIGTERM, signal.SIGHUP):   # a closed terminal still deletes the token
        signal.signal(signum, interrupt)
    session = None
    try:
        with warnings.catch_warnings(), q.open_tty() as tty:
            warnings.simplefilter("error", getpass.GetPassWarning)
            session, token = login(q, tty)
        bg.get_token = lambda base_url: token
        os.environ["GITEA_URL"] = q.URL
        reason = f"William break-glass with his own login (qfbg): {args.repo}#{args.pr}"
        return bg.main([args.repo, str(args.pr), reason] + (["--head", args.head] if args.head else []))
    except (Exception, KeyboardInterrupt) as error:
        q.report("qfbg failed:", type(error).__name__, str(error) if isinstance(error, q.ApplyError) else "")
        return 1
    finally:
        try:
            q.cleanup_session(session)
            verify_gone(q, session)
        finally:
            q._secrets.clear()
            lock.close()


if __name__ == "__main__":
    PINNED = globals().get("PINNED")
    if not isinstance(PINNED, dict):
        sys.exit("qfbg: run it through ~/qfbg (the pinned wrapper), not from the working tree")
    raise SystemExit(main(sys.argv[1:], PINNED, Path(__file__).resolve().parents[2]))
