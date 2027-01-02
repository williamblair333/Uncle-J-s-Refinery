#!/usr/bin/env python3
"""Ask William for one touch of his security key that approves one pull request. See docs/regent.md.

Run it only right after he said "approved" about this PR in this session. It needs no login: the caller names the PR
and its head commit, and the signed text it writes is posted as a review comment by someone else.
"""

import argparse
import contextlib
import fcntl
import importlib.util
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REGENT = Path(__file__).resolve().parents[1] / "qf_merge/regent.py"
KEYS = Path(os.getenv("REGENT_KEYS") or Path.home() / ".config/regent")
KEYGEN = os.getenv("REGENT_KEYGEN") or "/usr/bin/ssh-keygen"
TOUCH_SECONDS = float(os.getenv("REGENT_TOUCH_SECONDS") or 30)
GAVE_UP = 5     # a refusal comes at once; a key that answers "no" after this many seconds had waited for a touch
STOPS = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)     # Ctrl-C, the closed window, and kill
LIFE = 3600
LIST_LIFE = 7200    # the bot merges one PR per project and three in all per pass, so a long list needs longer
# Gitea refuses the bot's merge when a PR changes one of these, so a touch would be wasted (autark #260, 2026-12-29).
# The rule itself is protected_file_patterns on each repo's branch, which only an admin can read.
PROTECTED = (".gitea/workflows/", ".github/workflows/", ".quality/", "docs/quality-framework/")


def load_regent():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("regent", REGENT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def why_not(checkout, base, head):
    """Why a touch can't merge this PR, or None. A PR that can't be read is a no."""
    listing = subprocess.run(["git", "-C", str(checkout), "diff", "--name-only", "--no-renames", "-z",
                              f"refs/remotes/origin/{base}...{head}", "--"], capture_output=True, check=False)
    if listing.returncode:
        return f"{checkout} doesn't have commit {head[:12]} or origin/{base}; fetch them first."
    files = [name for name in listing.stdout.decode(errors="replace").split("\0") if name.startswith(PROTECTED)]
    if files:
        return (f"it changes protected files ({', '.join(files)}), which Gitea doesn't let the merge bot merge. "
                f"William approves it in the web page and runs ~/qfbg.")
    return None


def signature(keys, text, regent, seconds):
    """The key that signed and its signature, or None, None and why not, per key.

    An unplugged key fails at once; a plugged-in one waits for a touch. It stops waiting by itself after about 30
    seconds, and OpenSSH then says "incorrect passphrase" (2026-12-30). So the keys are asked in
    turn until the time is over.
    """
    end, reasons, waiting = time.monotonic() + seconds, {}, list(keys)
    while waiting:
        for key in list(waiting):
            begun = time.monotonic()
            if begun >= end:
                return None, None, {**reasons, **{k.name: reasons.get(k.name, "no touch in time") for k in waiting}}
            armored, why = ask(key, text, regent, end - begun)
            if armored:
                return key, armored, None
            if why is None:
                continue
            if time.monotonic() - begun >= GAVE_UP:
                reasons[key.name] = f"no touch in time (the key's last answer: {why})"
                continue
            waiting.remove(key)
            reasons[key.name] = why
            if "incorrect passphrase" in why:
                reasons[key.name] = f"the key wants its PIN, not only a touch ({why})"
    return None, None, reasons


def ask(key, text, regent, seconds):
    """One request to the key: its signature, or None and its words, or None twice when the time ran out."""
    # A stop while it starts waits until the finally below can end it. 3 of 80 quick Ctrl-Cs left it alive (2027-01-02).
    held = signal.pthread_sigmask(signal.SIG_BLOCK, STOPS)
    try:
        asking = subprocess.Popen([KEYGEN, "-Y", "sign", "-n", regent.NAMESPACE, "-f", str(key)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  start_new_session=True)   # no terminal: it can't stop to ask for a PIN
    except BaseException:
        signal.pthread_sigmask(signal.SIG_SETMASK, held)
        raise
    try:
        signal.pthread_sigmask(signal.SIG_SETMASK, held)
        armored, words = asking.communicate(text.encode(), timeout=seconds)
    except subprocess.TimeoutExpired:
        return None, None
    finally:
        # Its helper does the waiting. Left alive, it would take the next touch, meant for something else.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(asking.pid, signal.SIGKILL)
        asking.wait()
    if asking.returncode:
        words = words.decode(errors="replace").strip().splitlines()
        return None, words[-1] if words else f"ssh-keygen ended with {asking.returncode}"
    return armored.decode("ascii"), None


def signed(repo, pr, head, base, checkout=None, refuse="To refuse, don't touch it."):
    """Ask for the touch. (0, the signed comment, the key's name), or (exit code, None, None) after saying why."""
    now = int(time.time())
    return touch(lambda regent: regent.statement(repo, pr, head, base, now, now + LIFE), [(repo, pr, head, base)],
                 f"Touch the key to approve {repo} PR {pr}, commit {head[:12]}, into {base}. {refuse}",
                 lambda: why_not(checkout, base, head) if checkout else None)


def signed_list(rows, refuse):
    """Like signed(), for one touch that approves every (repo, pr, head, base) in rows."""
    now = int(time.time())
    return touch(lambda regent: regent.list_statement(rows, now, now + LIST_LIFE), rows,
                 f"Touch the key ONCE to approve {'this one' if len(rows) == 1 else f'these {len(rows)}'}. {refuse}")


def touch(statement, rows, words, refused=lambda: None):
    """One touch for the text that statement(regent) gives, checked for every row. Returns what signed() does."""
    regent = load_regent()
    keys = sorted(path.with_suffix("") for path in KEYS.glob("*.pub"))
    if not keys:
        print(f"No approval keys in {KEYS}. Make them first: docs/regent.md, Install.")
        return 1, None, None
    try:
        text = statement(regent)
    except regent.Invalid as why:
        print(f"Not asked: {why}")
        return 2, None, None
    if why := refused():
        print(f"Not asked: {why}")
        return 2, None, None
    with (KEYS / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Not asked: another approval is waiting for a touch.")
            return 1, None, None
        for stop in STOPS:      # a closed window used to end only this tool, and the request took the next touch
            if signal.getsignal(stop) == signal.SIG_DFL:
                signal.signal(stop, signal.default_int_handler)
        print(words, flush=True)
        key, armored, reasons = signature(keys, text, regent, TOUCH_SECONDS)
        if not armored:
            print("Not approved. " + "; ".join(f"{name}: {why}" for name, why in sorted(reasons.items())))
            return 1, None, None
    comment = text + armored
    # The bot's own check, so a signature it would refuse is found here and not after a silent wait.
    with tempfile.TemporaryDirectory(prefix="regent-") as folder:
        signers = Path(folder, "signers")
        kind, blob = key.with_suffix(".pub").read_text(encoding="ascii").split()[:2]
        signers.write_text(f'{regent.PRINCIPAL} namespaces="{regent.NAMESPACE}" {kind} {blob}\n', encoding="ascii")
        try:
            for repo, pr, head, base in rows:
                regent.check(comment, repo, pr, head, base, int(time.time()), 0, signers)
        except regent.Invalid as why:
            print(f"Not approved: the bot would refuse this signature ({why}).")
            return 1, None, None
    return 0, comment, key.name


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", help="owner/name")
    parser.add_argument("pr", type=int)
    parser.add_argument("head", help="the full commit he approved, never a newer one")
    parser.add_argument("--base", default="main")
    parser.add_argument("--out", type=Path, required=True, help="where the signed comment goes")
    look = parser.add_mutually_exclusive_group(required=True)
    look.add_argument("--checkout", type=Path, help="a local clone with the commit, to see which files the PR changes")
    look.add_argument("--no-checkout", action="store_true", help="skip that look, for a trial")
    args = parser.parse_args(argv)
    code, comment, key = signed(args.repo, args.pr, args.head, args.base, args.checkout)
    if code:
        return code
    args.out.write_text(comment, encoding="ascii")
    print(f"Signed with {key}. Post {args.out} unchanged as a review comment on the PR within an hour.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
