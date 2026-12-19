"""~/qfx3: X3 + X5 as one William-run command. `bash ~/qfx3 [apply|check|revoke|undo]`.

apply (default), resumable: every finished step is in the journal and a rerun starts at the first unfinished one.
  0. preflight: run as bill on a terminal, qf-merge.timer active, ~/qfbg present, no other qfx3 running.
     Hosts: `getent hosts gitea.home.arpa` gives the IP; the run prints gitea.home.arpa and <IP>:3000 and William
     answers y, or n and types the extra host(s). Nothing is hard-coded but the name.
  1. agent-bot becomes a write collaborator on bill/skillforge and bill/write_well (an existing grant is recorded,
     and undo removes only what this run added or raised).
  2. the stored Gitea credential for each host is backed up (0600) and removed (cred_step.py).
  3. bill's sudoers NOPASSWD: lines become PASSWD: (sudoers_edit.py; one root helper restores on any failure).
  then check.
check: for each host `git credential fill` returns no password; sudo needs a password (`sudo -n true` fails and
  `sudo -n -l` shows no NOPASSWD); agent-bot has write on both repos; approval-watch stops with rc 10 (retired). Each
  check is written to the journal with its time and result.
revoke: refused unless apply finished and the checks have passed without a failure for at least 12 h. William deletes
  bill's token named `automation` by hand in the web UI (no CLI: Gitea's token API needs basic auth, which WebAuthn
  forbids). The run proves it: the backed-up stored credential must answer GET /user (as bill) before, and 401 after
  William types DONE. Only then is the backup deleted.
undo: reverses steps 3, 2, 1 from the journal. After revoke the restored credential is a dead token.

Gitea access is William's own login: a browser sign-in with his security key (OAuth2 PKCE, oauth_login.py through
qfmc.authenticate), an access token that expires in 1 h and is never written anywhere. Run only through the pinned wrapper built
by make_qfx3.py: it verifies every pinned file and passes their bytes in PINNED, so qfx3's own modules never load
from the tree. One exception: check runs approval-watch (and gitea_pr) from the checkout as a subprocess; the wrapper
verified those files at start, but a same-user process could change them during the run and fake that one check line.

Exit codes: 0 ok, 1 not bill / another run holds the lock, 3 refused (nothing changed by this run), 4 failed,
5 check failed.
"""
import argparse
import ctypes
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import signal
import subprocess
import sys
import time
import types

QFMC = "scripts/qf_merge/qfmc.py"
CRED = "scripts/qf_x3/cred_step.py"
SUDOERS = "scripts/qf_x3/sudoers_edit.py"
WATCH = "scripts/qf_approval_watch.py"
NAME = "gitea.home.arpa"
REPOS = ("bill/skillforge", "bill/write_well")
BOT = "agent-bot"
USER = "bill"
AUTOMATION = "automation"
REVOKE_AFTER = 12 * 3600
CHECK_FRESH = 3600
TIMER = "qf-merge.timer"
ROOT_BACKUPS = "/var/backups/qfx3"
HOST_RE = re.compile(r"^(?:[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?$")
WRITE = ("write", "admin", "owner")
PR_SET_DUMPABLE = 4


class Refused(RuntimeError):
    """Stopped before a change; the message says what a person must do."""


def no_dump():
    """Same as qfbg: agent sessions run as bill and must not read this process's memory (the login token)."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE)")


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


def state_dir():
    return Path.home() / ".local/state/quality-framework/qfx3"


class Journal:
    """journal.json in the state dir: hosts, finished steps, checks, revoke. Written to a temp file then renamed."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {"steps": {}, "checks": []}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(self.data, handle, indent=1, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)
        dfd = os.open(self.path.parent, os.O_RDONLY)   # the rename itself on disk too
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)

    def done(self, step):
        return step in self.data["steps"]

    def record(self, step, entry):
        self.data["steps"][step] = entry
        self.save()


def run_lock(directory):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = open(directory / ".lock", "a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


# ---- step 0: preflight and hosts ------------------------------------------------------------------------------------

def timer_active():
    return subprocess.run(["/usr/bin/systemctl", "is-active", "--quiet", TIMER], check=False).returncode == 0


def resolve(name=NAME):
    """The first address getent gives for name, or None."""
    out = subprocess.run(["/usr/bin/getent", "hosts", name], capture_output=True, text=True, check=False)
    for line in out.stdout.splitlines():
        try:
            return str(ipaddress.ip_address(line.split()[0]))
        except (ValueError, IndexError):
            continue
    return None


def ask(tty, prompt, valid):
    for _ in range(5):
        tty.write(prompt)
        tty.flush()
        raw = tty.readline()
        if raw == "":
            raise KeyboardInterrupt
        answer = raw.strip()
        if valid(answer):
            return answer
    raise Refused("no valid answer; nothing changed")


def discover_hosts(tty, address):
    hosts = [NAME]
    if address:
        hosts.append((f"[{address}]" if ":" in address else address) + ":3000")
    tty.write("The stored Gitea credential will be removed for these hosts:\n" + "".join(f"  {h}\n" for h in hosts))
    if ask(tty, "Is that every host you push to Gitea with? [y/n]: ", lambda a: a.lower() in ("y", "n")).lower() == "n":
        tty.write("Type each extra host (name or name:port), one per line; an empty line ends the list.\n")
        while True:
            extra = ask(tty, "extra host: ", lambda a: a == "" or bool(HOST_RE.fullmatch(a)))
            if not extra:
                break
            if extra not in hosts:
                hosts.append(extra)
    return hosts


def preflight(home):
    if not timer_active():
        raise Refused(f"{TIMER} is not active: run bash ~/qfmc probe-and-enable first (after X3 only the merge bot "
                      "merges)")
    if not (home / "qfbg").is_file():
        raise Refused("~/qfbg is missing: it is how protected-path PRs merge after X3; ask the manager to build it")


# ---- Gitea with William's own login ----------------------------------------------------------------------------------

def login(q):
    """William's browser sign-in (qfmc.authenticate); nothing is minted, so nothing is left to delete."""
    session = q.authenticate()
    q.verify_admin(session)
    return session


def credential_answer(q, secret):
    """GET /user with a stored credential: (HTTP status, login or None). 401 = not a live token."""
    try:
        me = q.api("token " + secret, "GET", "/user")
    except q.ApplyError as exc:   # fixed text "Gitea HTTP <n>"
        return int(str(exc).rsplit(" ", 1)[1]), None
    return 200, me.get("login") if isinstance(me, dict) else None


# ---- step 1: agent-bot collaborator ----------------------------------------------------------------------------------

def permission(q, auth, repo):
    """agent-bot's permission on repo, or None when it is not a collaborator."""
    if q.api(auth, "GET", f"/repos/{repo}/collaborators/{BOT}", missing=True) is None:
        return None
    return q.api(auth, "GET", f"/repos/{repo}/collaborators/{BOT}/permission")["permission"]


def collaborator(q, auth, report, progress=None, save=lambda: None):
    """progress is the journal's record, updated and saved BEFORE each PUT: a run cut off between two repos still
    knows what it changed, so undo removes it (review 12-19). A rerun keeps what an earlier attempt recorded."""
    progress = {"added": [], "raised": {}} if progress is None else progress
    for repo in REPOS:
        if q.api(auth, "GET", f"/repos/{repo}", missing=True) is None:
            raise Refused(f"{repo} not found on Gitea; nothing changed")
    for repo in REPOS:
        before = permission(q, auth, repo)
        if before in WRITE:
            report(f"{repo}: {BOT} already has {before}; left as it was")
            continue
        if before is None:
            progress["added"].append(repo)
        else:
            progress["raised"][repo] = before
        save()
        q.api(auth, "PUT", f"/repos/{repo}/collaborators/{BOT}", {"permission": "write"})
        report(f"{repo}: {BOT} {before or 'not a collaborator'} -> write")
    return progress


def undo_collaborator(q, auth, entry, report):
    for repo in entry.get("added", []):
        q.api(auth, "DELETE", f"/repos/{repo}/collaborators/{BOT}", missing=True)
        report(f"{repo}: {BOT} removed")
    for repo, before in entry.get("raised", {}).items():
        q.api(auth, "PUT", f"/repos/{repo}/collaborators/{BOT}", {"permission": before})
        report(f"{repo}: {BOT} back to {before}")


# ---- check ------------------------------------------------------------------------------------------------------------

def approval_watch_retired(root, env=None):
    """approval-watch must stop at once with rc 10: no stored credential is left for it."""
    run_env = {k: v for k, v in (os.environ if env is None else env).items() if k not in ("GITEA_TOKEN", "GITEA_URL")}
    # With nothing stored, `git credential fill` would ask for a username on William's terminal and hang the check:
    # no prompts, and a new session with no controlling terminal.
    run_env.update(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/bin/false", SSH_ASKPASS="/bin/false")
    try:
        # -B: importing gitea_pr must not write a .pyc into the pinned checkout, which the next run would refuse as
        # dirty (found by the end-to-end test; -I ignores PYTHONDONTWRITEBYTECODE).
        out = subprocess.run([sys.executable, "-I", "-B", str(root / WATCH), REPOS[0], "1", "--deadline-min", "1",
                              "--interval", "5", "--dry-run"], env=run_env, capture_output=True, text=True,
                             timeout=90, stdin=subprocess.DEVNULL, start_new_session=True)
    except subprocess.TimeoutExpired:
        return False
    return out.returncode == 10


def check(q, auth, journal, cs, se, root, report, sudo=("sudo",), watch=approval_watch_retired):
    results = []

    def line(ok, what):
        results.append(ok)
        report(("ok   " if ok else "FAIL ") + what)

    for host in journal.data.get("hosts", [NAME]):
        line(not cs.lookup(host), f"no stored credential for {host}")
    left = se.nopasswd_left(sudo)
    line(left == [], "sudo asks for a password (no NOPASSWD grant left)" if left == [] else
         "sudo still has NOPASSWD: " + ("; ".join(left) if left else "could not tell (sudo -n -l)"))
    for repo in REPOS:
        perm = permission(q, auth, repo)
        line(perm in WRITE, f"{repo}: {BOT} has {perm or 'no access'}")
    line(watch(root), "approval-watch stops with rc 10 (retired at X3)")
    # The OAuth login can't list bill's tokens (Gitea wants basic auth there), so the token's state comes from revoke.
    revoked = journal.data.get("revoked")
    report(f"info token {AUTOMATION}: " + (
        "revoked " + time.strftime("%Y-%m-%d %H:%M", time.localtime(revoked))
        + (" (proved: the stored credential answered 401)" if journal.data.get("revoke_verified") else
           " (not proved: no stored credential to test)") if revoked else
        "not revoked yet; bash ~/qfx3 revoke once checks have passed 12 h"))
    ok = all(results)
    journal.data["checks"].append({"at": time.time(), "ok": ok})
    journal.save()
    report("CHECK PASSED" if ok else "CHECK FAILED")
    return ok


def revoke_refusal(journal, now):
    """None when revoke may run, else why not."""
    if not journal.data.get("applied"):
        return "apply has not finished; run bash ~/qfx3"
    checks = journal.data.get("checks", [])
    if not checks or not checks[-1]["ok"]:
        return "the last check did not pass; run bash ~/qfx3 check"
    # The streak must also end now: one check 13 h ago proves nothing about today (review 12-19).
    if now - checks[-1]["at"] > CHECK_FRESH:
        return "the last check is over an hour old; run bash ~/qfx3 check, then bash ~/qfx3 revoke"
    streak = []
    for item in checks:
        streak = streak + [item] if item["ok"] else []
    since = streak[0]["at"]
    if now - since < REVOKE_AFTER:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(since + REVOKE_AFTER))
        return f"checks have passed for under 12 h; after {when} run bash ~/qfx3 check, then bash ~/qfx3 revoke"
    return None


NO_CLI = ("CLI: none while your security keys are enrolled: Gitea's token API needs basic auth, and WebAuthn makes it "
          "refuse basic auth for bill.")
DELETE_BY_HAND = f"""Delete the token by hand now:
  browser: https://{NAME}/user/settings/applications > Access Tokens > Delete next to '{AUTOMATION}' > Yes.
  {NO_CLI}"""
REMINT = f"""To mint a replacement by hand (only if something you rely on needed it):
  browser: https://{NAME}/user/settings/applications > Generate New Token, name {AUTOMATION}, pick the scopes it needs.
  {NO_CLI}"""


# ---- modes ------------------------------------------------------------------------------------------------------------

def mode_apply(q, cs, se, journal, home, root, tty_open, watch):
    if journal.data.get("applied"):
        raise Refused("already applied: bash ~/qfx3 check, or bash ~/qfx3 undo")
    preflight(home)
    with tty_open() as tty:
        if "hosts" not in journal.data:
            journal.data["hosts"] = discover_hosts(tty, resolve())
            journal.save()
    # Hosts first, sign-in last: the access token lasts 1 h, so no prompt of ours eats into it.
    session = login(q)
    if not journal.done("collaborator"):
        q.report("step 1: agent-bot write collaborator")
        progress = journal.data.setdefault("collaborator_progress", {"added": [], "raised": {}})
        journal.record("collaborator", collaborator(q, session.auth, q.report, progress, journal.save))
    if not journal.done("credential"):
        q.report("step 2: stored Gitea credential")
        backup = state_dir() / f"credential-backup-{q.stamp()}.json"
        journal.record("credential", cs.remove(journal.data["hosts"], backup, report=q.report))
    if not journal.done("sudoers"):
        q.report("step 3: sudo NOPASSWD -> PASSWD")
        def started(run_dir, files):   # journaled BEFORE the first install (review 12-19)
            journal.data["sudoers_started"] = {"run_dir": run_dir, "changed": files}
            journal.save()

        try:
            journal.record("sudoers", se.run(USER, ROOT_BACKUPS, report=q.report, on_start=started))
        except se.Refused as exc:
            if "sudoers_started" not in journal.data:
                raise Refused(f"step 3 refused, steps 1-2 stay done: {exc}\nFix it, then bash ~/qfx3 again "
                              "(it resumes at step 3), or bash ~/qfx3 undo") from None
            raise RuntimeError(f"step 3 stopped after it began: {exc}") from None
        except BaseException:
            if "sudoers_started" in journal.data:
                q.report("step 3 stopped after the first install began: sudoers MAY be modified. Backups: "
                         + journal.data["sudoers_started"]["run_dir"] + ". bash ~/qfx3 undo puts them back.")
            raise
        journal.data.pop("sudoers_started", None)
        journal.save()
    journal.data["applied"] = time.time()
    journal.save()
    return 0 if check(q, session.auth, journal, cs, se, root, q.report, watch=watch) else 5


def mode_check(q, cs, se, journal, root, tty_open, watch):
    session = login(q)
    return 0 if check(q, session.auth, journal, cs, se, root, q.report, watch=watch) else 5


def stored_secrets(entry):
    """The distinct stored credentials step 2 backed up (gitea.home.arpa and <IP>:3000 usually hold the same one)."""
    if not entry.get("backup"):
        return []
    try:
        items = json.loads(Path(entry["backup"]).read_text())
    except (OSError, ValueError):
        raise Refused(f"can't read the credential backup {entry['backup']}; nothing changed. If it is gone on "
                      "purpose, ask the manager how to record the revoke") from None
    secrets_ = []
    for item in items:
        if item.get("password") and item["password"] not in secrets_:
            secrets_.append(item["password"])
    return secrets_


def mode_revoke(q, journal, tty_open, now):
    """William deletes `automation` in the web UI; the run proves it with the stored credential step 2 backed up:
    it must work (as bill) before and answer 401 after. A credential that already answers 401 proves nothing (any
    junk string does), so that case stops and keeps the backup (pre-mortem 12-19)."""
    if journal.data.get("revoked"):
        raise Refused("already revoked " + time.strftime("%Y-%m-%d %H:%M", time.localtime(journal.data["revoked"])))
    why = revoke_refusal(journal, now)
    if why:
        raise Refused("revoke refused: " + why)
    entry = journal.data["steps"].get("credential") or {}
    stored = [q.remember(s) for s in stored_secrets(entry)]
    for secret in stored:
        status, login_name = credential_answer(q, secret)
        if status == 401:
            raise Refused("the backed-up stored credential already answers 401, so it can't prove that "
                          f"'{AUTOMATION}' is deleted. Nothing changed; the backup stays: {entry['backup']}")
        # Only 200 (or 403: a live token without read:user) shows it is live. A 5xx, 429 or redirect proves nothing,
        # and a dead credential would then "pass" with the 401 afterwards (review 12-19).
        if status not in (200, 403):
            raise Refused(f"the stored credential check answered {status}, which can't show it is live; nothing "
                          f"changed, the backup stays. Try bash ~/qfx3 revoke again later")
        if login_name is not None and login_name != USER:
            raise Refused(f"the backed-up stored credential belongs to {login_name}, not {USER}; nothing changed")
        q.report(f"stored credential works now: GET /user answers {status}"
                 + (f" as {login_name}" if login_name else " (its scopes don't show the login)"))
    if not stored:
        q.report("no stored credential was removed at apply, so this run can't prove the delete; "
                 "the journal will say 'not proved'")
    with tty_open() as tty:
        q.report(DELETE_BY_HAND)
        answer = ask(tty, f"Type DONE once '{AUTOMATION}' is deleted (anything still using it stops), "
                          "NO to stop: ", lambda a: a in ("DONE", "NO"))
        if answer != "DONE":
            raise Refused("stopped; nothing changed")
    for secret in stored:
        status, _ = credential_answer(q, secret)
        if status != 401:
            raise RuntimeError(f"the stored credential still answers {status}: '{AUTOMATION}' is not deleted (or "
                               "the credential is another token). The backup stays; delete the token, then "
                               "bash ~/qfx3 revoke again")
    if stored:
        q.report(f"token {AUTOMATION} revoked: the stored credential now answers 401")
    journal.data["revoked"] = time.time()
    journal.data["revoke_verified"] = bool(stored)
    journal.save()
    # The backup is the stored credential in plain text, readable by any bill process (agents included) until now
    # (review 12-19): revoke deletes it and proves it is gone.
    if entry.get("backup"):
        backup = Path(entry["backup"])
        backup.unlink(missing_ok=True)
        if backup.exists():
            raise RuntimeError("could not delete the credential backup " + str(backup))
        entry["backup"] = None
        entry["backup_deleted"] = time.time()
        journal.save()
        q.report("deleted the credential backup " + str(backup))
    q.report(REMINT)
    return 0


def mode_undo(q, cs, se, journal, tty_open):
    steps = journal.data["steps"]
    progress = journal.data.get("collaborator_progress", {})
    if not steps and not (progress.get("added") or progress.get("raised")) and "sudoers_started" not in journal.data:
        raise Refused("nothing to undo: the journal has no finished step")
    if journal.data.get("revoked"):
        q.report(f"note: token {AUTOMATION} was revoked; the restored credential will not work.\n" + REMINT)
    sudoers = steps.get("sudoers") or journal.data.get("sudoers_started") or {}   # a step 3 cut off mid-run too
    if sudoers.get("changed"):
        q.report("undo step 3: sudo asks for your password to put the sudoers backups back")
        if not se.undo(sudoers["run_dir"]):
            raise RuntimeError("sudoers undo failed; see the README Undo section for the by-hand steps")
    steps.pop("sudoers", None)
    journal.data.pop("sudoers_started", None)
    journal.save()
    if steps.get("credential", {}).get("backup"):
        back = cs.undo(Path(steps["credential"]["backup"]))
        missing = [h for h in steps["credential"]["removed"] if h not in back]
        if missing:   # keep the journal entry and the backup pointer: a rerun of undo tries again
            raise RuntimeError("stored credential not back for " + ", ".join(missing) + "; the backup is "
                               + steps["credential"]["backup"])
        q.report("undo step 2: stored credential back for " + ", ".join(back))
    steps.pop("credential", None)
    journal.save()
    entry = steps.get("collaborator") or progress
    if entry.get("added") or entry.get("raised"):
        undo_collaborator(q, login(q).auth, entry, q.report)
    steps.pop("collaborator", None)
    journal.data.pop("collaborator_progress", None)
    journal.data.pop("applied", None)
    journal.save()
    journal.path.replace(journal.path.with_name(f"journal.undone-{q.stamp()}.json"))
    q.report("UNDO DONE")
    return 0


def run(mode, q, cs, se, root, home=None, tty_open=None, watch=approval_watch_retired, now=None):
    home = Path.home() if home is None else home
    tty_open = tty_open or q.open_tty
    lock = run_lock(state_dir())
    if lock is None:
        print("qfx3: another qfx3 run is in progress", file=sys.stderr)
        return 1
    for signum in (signal.SIGTERM, signal.SIGHUP):   # a closed terminal still runs the journal/rollback paths
        signal.signal(signum, interrupt)
    try:
        journal = Journal(state_dir() / "journal.json")
        if mode == "apply":
            return mode_apply(q, cs, se, journal, home, root, tty_open, watch)
        if mode == "check":
            return mode_check(q, cs, se, journal, root, tty_open, watch)
        if mode == "revoke":
            return mode_revoke(q, journal, tty_open, time.time() if now is None else now)
        return mode_undo(q, cs, se, journal, tty_open)
    except Refused as exc:
        q.report("REFUSED: " + str(exc))
        return 3
    except (Exception, KeyboardInterrupt) as error:
        # Our own RuntimeErrors (and qfmc's ApplyError) carry fixed, secret-free text; report() redacts anyway.
        q.report("qfx3 failed:", type(error).__name__, str(error) if isinstance(error, RuntimeError) else "")
        return 4
    finally:
        q._secrets.clear()
        lock.close()


def main(argv, pinned, root):
    parser = argparse.ArgumentParser(prog="qfx3", description="X3 + X5: remove bill's stored Gitea and sudo power")
    parser.add_argument("mode", nargs="?", default="apply", choices=["apply", "check", "revoke", "undo"])
    mode = parser.parse_args(argv).mode
    if pwd.getpwuid(os.getuid()).pw_name != USER:
        print("qfx3: run as bill", file=sys.stderr)
        return 1
    try:
        q = load("qfmc", QFMC, pinned, root)
        q.use_pinned(pinned, root)
        cs = load("cred_step", CRED, pinned, root)
        se = load("sudoers_edit", SUDOERS, pinned, root)
        no_dump()
        state_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    except Exception as exc:   # before any change; no secret exists yet
        print(f"qfx3: could not start: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4
    return run(mode, q, cs, se, root)


if __name__ == "__main__":
    PINNED = globals().get("PINNED")
    if not isinstance(PINNED, dict):
        sys.exit("qfx3: run it through ~/qfx3 (the pinned wrapper), not from the working tree")
    raise SystemExit(main(sys.argv[1:], PINNED, Path(__file__).resolve().parents[2]))
