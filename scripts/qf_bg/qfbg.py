"""William's own-login break-glass merge: `bash ~/qfbg <owner>/<repo> <N> [--head <sha>]`.

After X3 no stored credential can lift branch protection. Gitea 28.4.0 refuses every API merge of a PR that changes
protected_file_patterns with 405 "Changed protected files", even for the site admin with an approval on the head
(proven on the real image 12-19). So a protected-path PR merges only through docs/quality-framework/break_glass.py,
run by William with his own login:

1. William signs in in his browser with his security key and approves qf-cli (oauth_login.py through qfmc.authenticate;
   since 12-19 WebAuthn makes Gitea refuse basic auth for bill, so there is no password, TOTP or minted token).
2. Run break_glass.main() in this process with that access token (never env, argv, a file or git credential fill).
   break_glass.py (protected, unchanged) sends "token <x>"; Gitea 28.4.0 accepts an OAuth access token in that form
   (measured 12-19; tests/test_qfbg_real_gitea.py merges through it).
3. Nothing to delete: the API can't delete an OAuth access token; it expires 1 h after the sign-in.

Run only through the pinned wrapper built by make_qfbg.py. It reads every pinned file once, checks its sha256, and
passes the verified bytes in PINNED, so nothing here loads code from the working tree.
"""
import argparse
import ctypes
import fcntl
import os
from pathlib import Path
import pwd
import re
import signal
import sys
import types

BREAK_GLASS = "docs/quality-framework/break_glass.py"
QFMC = "scripts/qf_merge/qfmc.py"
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
    """One qfbg at a time: two runs on the same repo would lift and restore its branch protection over each other.
    (It began as the guard for the qf-bg-* token sweep, gone since the OAuth login.)"""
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


def login(q):
    """William's browser sign-in; returns the raw access token (break_glass adds its own "token " prefix)."""
    session = q.authenticate()
    q.verify_admin(session)
    return session.auth.split(" ", 1)[1]


def main(argv, pinned, root):
    args = parse(argv)
    if pwd.getpwuid(os.getuid()).pw_name != "bill":
        print("qfbg: run as bill", file=sys.stderr)
        return 1
    q = load("qfmc", QFMC, pinned, root)
    q.use_pinned(pinned, root)
    bg = load("break_glass", BREAK_GLASS, pinned, root)
    return run(args, q, bg)


def run(args, q, bg):
    if not (callable(getattr(bg, "get_token", None)) and callable(getattr(bg, "main", None))):
        print("qfbg: break_glass.py has no get_token()/main(); rebuild qfbg for this version", file=sys.stderr)
        return 1
    no_dump()
    lock = run_lock()
    if lock is None:
        print("qfbg: another qfbg run is in progress; wait for it", file=sys.stderr)
        return 1
    for signum in (signal.SIGTERM, signal.SIGHUP):   # a closed terminal still runs break_glass's protection restore
        signal.signal(signum, interrupt)
    try:
        token = login(q)
        bg.get_token = lambda base_url: token
        os.environ["GITEA_URL"] = q.URL
        reason = f"William break-glass with his own login (qfbg): {args.repo}#{args.pr}"
        return bg.main([args.repo, str(args.pr), reason] + (["--head", args.head] if args.head else []))
    except (Exception, KeyboardInterrupt) as error:
        # ApplyError and oauth_login's LoginError carry fixed, secret-free text; report() redacts anyway.
        fixed = isinstance(error, q.ApplyError) or type(error).__name__ == "LoginError"
        q.report("qfbg failed:", type(error).__name__, str(error) if fixed else "")
        return 1
    finally:
        q._secrets.clear()
        lock.close()


if __name__ == "__main__":
    PINNED = globals().get("PINNED")
    if not isinstance(PINNED, dict):
        sys.exit("qfbg: run it through ~/qfbg (the pinned wrapper), not from the working tree")
    raise SystemExit(main(sys.argv[1:], PINNED, Path(__file__).resolve().parents[2]))
