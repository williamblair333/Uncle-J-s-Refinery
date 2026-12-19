"""qfx3 step 3: bill's sudoers lines go NOPASSWD: -> PASSWD:, through ONE root helper that can always restore.

Rewritten, not deleted: if a NOPASSWD line is bill's only grant, deleting it would take sudo away entirely. With
PASSWD he still has sudo, with his password. That only works if the password is usable, so the step refuses unless
`passwd -S bill` says P and a fresh `sudo -k; sudo true` prompt succeeds first.

The root helper is started once, while NOPASSWD still works, and holds a pipe to this process. It reads the files,
makes the backups, installs each edit (visudo -cf on a temp copy, atomic mv, then visudo -c on the whole set), and
restores the backups if anything after that fails. The restore needs no new sudo: after the edit a wrong or
unusable password would otherwise lock William out of sudo on his own workstation (pre-mortem HIGH, 12-19).
"""
from __future__ import annotations

import base64
import grp
import json
import os
import pwd
import re
import subprocess
import sys

SUDOERS = "/etc/sudoers"
SUDOERS_D = "/etc/sudoers.d"
# Absolute paths (review 12-19): Debian puts ~/.local/bin first on PATH, so a bare "su" could be an agent's fake that
# captures William's password and exits 0. The wrapper also resets PATH; these hold without it.
SUDO = ("/usr/bin/sudo",)
SU = "/usr/bin/su"
NOPASSWD = re.compile(r"\bNOPASSWD(\s*:)")
# "#1000 ALL=..." is a uid user spec to sudo, not a comment (review 12-19): only "#" not followed by a digit or
# "include" is a comment.
_SKIP = re.compile(r"^\s*(?:$|#(?![0-9]|include)|Defaults|(?:User|Runas|Host|Cmnd|Cmd)_Alias\b)")
_INCLUDE = re.compile(r"^\s*[#@]include(dir)?\s+(\S+)")

# Runs as root. One JSON request per line on stdin, one JSON reply per line on stdout.
HELPER = r'''
import base64, fcntl, json, os, signal, subprocess, sys, time
# Ctrl-C or a closed terminal reach this process too: ignore them, so it is always alive to restore. It restores on
# every way out but an explicit "commit": "quit" without one, stdin EOF (the caller died), or a fatal error.
for _sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(_sig, signal.SIG_IGN)
SUDOERS, SUDOERS_D, BACKUPS = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(BACKUPS, mode=0o700, exist_ok=True)
lock = open(os.path.join(BACKUPS, ".lock"), "a")
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    print(json.dumps({"ok": False, "error": "another qfx3 sudoers run holds the lock"}), flush=True)
    sys.exit(1)
run_dir = os.path.join(BACKUPS, time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
os.makedirs(run_dir, mode=0o700, exist_ok=True)
saved = {}

def visudo(*args):
    return subprocess.run(["/usr/sbin/visudo", "-c", *args], capture_output=True, text=True)

def files():
    out = [SUDOERS]
    if os.path.isdir(SUDOERS_D):
        for name in sorted(os.listdir(SUDOERS_D)):
            path = os.path.join(SUDOERS_D, name)
            if "." not in name and not name.endswith("~") and os.path.isfile(path):   # what sudo reads
                out.append(path)
    return out

def restore():
    for path, (data, mode) in saved.items():
        tmp = path + ".qfx3-restore"
        with open(tmp, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    return visudo().returncode == 0

print(json.dumps({"ok": True, "ready": True, "run_dir": run_dir}), flush=True)
committed = False
for line in sys.stdin:
    try:
        req = json.loads(line)
        op = req["op"]
    except Exception:
        break
    try:
        if op == "commit":
            committed = True
            reply = {"ok": True}
        elif op == "quit":
            reply = {"ok": True, "restored": restore() if saved and not committed else None}
            print(json.dumps(reply), flush=True)
            saved.clear()
            break
        elif op == "passwd_status":
            out = subprocess.run(["/usr/bin/passwd", "-S", req["user"]], capture_output=True, text=True)
            reply = {"ok": True, "status": (out.stdout.split() + ["?", "?"])[1]}
        elif op == "check":
            r = visudo()
            reply = {"ok": r.returncode == 0, "error": (r.stdout + r.stderr)[-500:]}
        elif op == "read":
            reply = {"ok": True, "files": {p: base64.b64encode(open(p, "rb").read()).decode() for p in files()}}
        elif op == "install":
            path, data = req["path"], base64.b64decode(req["data"])
            if path not in files():
                raise ValueError("not a sudoers file sudo reads: " + path)
            st = os.stat(path)
            old = open(path, "rb").read()
            backup = os.path.join(run_dir, path.strip("/").replace("/", "__"))
            with open(backup, "wb") as f:   # on disk before anything changes: undo depends on it
                f.write(old)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(backup, 0o400)
            saved.setdefault(path, (old, st.st_mode & 0o7777))
            tmp = path + ".qfx3-new"   # the "." keeps sudo from reading it while it exists
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, st.st_mode & 0o7777)
            os.chown(tmp, st.st_uid, st.st_gid)
            r = visudo("-f", tmp)
            if r.returncode:
                os.unlink(tmp)
                reply = {"ok": False, "error": "visudo -cf rejected the edit: " + (r.stdout + r.stderr)[-300:]}
            else:
                os.replace(tmp, path)
                if visudo().returncode:
                    reply = {"ok": False, "error": "visudo -c failed after install", "restored": restore()}
                else:
                    reply = {"ok": True, "backup": backup}
        elif op == "restore":
            reply = {"ok": restore(), "restored": sorted(saved)}
        else:
            reply = {"ok": False, "error": "unknown op"}
    except Exception as exc:
        reply = {"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:200]}
    try:
        print(json.dumps(reply), flush=True)
    except OSError:   # the caller is gone
        break
if saved and not committed:   # stdin closed or the caller vanished mid-run: put every file back
    restore()
'''


class Refused(RuntimeError):
    """A finding that stops the step before any change."""


def classify(text: str, user: str, groups: set[str], uid: int | None = None) -> tuple[str, list[str], list[str]]:
    """Return (new text, bill's rewritten lines, lines that block the step).

    A NOPASSWD line is bill's when every name in its user list is bill or one of his groups (%group). Anything else
    with NOPASSWD (another user, ALL, an alias, a uid) blocks: we never touch other users' grants. So do a NOPASSWD
    line continued with a backslash and an include outside /etc/sudoers.d: both are left for a person to read.
    """
    out, mine, blocked = [], [], []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.rstrip().endswith("\\"):
            j = i
            while j < len(lines) and lines[j].rstrip().endswith("\\"):
                j += 1
            chunk = lines[i:j + 1]
            if any(NOPASSWD.search(x) for x in chunk):
                blocked.append("continued line: " + " ".join(x.strip() for x in chunk)[:160])
            out.extend(chunk)
            i = j + 1
            continue
        inc = _INCLUDE.match(line)
        if inc and not (inc.group(1) and inc.group(2).rstrip("/") == SUDOERS_D):
            blocked.append("include outside " + SUDOERS_D + ": " + line.strip())
        if _SKIP.match(line) or inc or not NOPASSWD.search(line):
            out.append(line)
            i += 1
            continue
        who = [w.strip() for w in line.split(None, 1)[0].split(",")]
        # "#<uid>" names a user by uid: bill's own uid is his line; any other "#N" is someone else's and blocks.
        if all(w == user or (uid is not None and w == f"#{uid}") or (w.startswith("%") and w[1:] in groups)
               for w in who):
            new = NOPASSWD.sub(r"PASSWD\1", line)
            out.append(new)
            mine.append(line.strip())
        else:
            blocked.append("not " + user + "'s: " + line.strip())
            out.append(line)
        i += 1
    return "\n".join(out), mine, blocked


def user_groups(user: str) -> set[str]:
    gid = pwd.getpwnam(user).pw_gid
    return {g.gr_name for g in grp.getgrall() if user in g.gr_mem} | {grp.getgrgid(gid).gr_name}


class Helper:
    """The one root process. Start it while NOPASSWD still works; it outlives every later sudo prompt."""

    def __init__(self, backups: str, sudo=SUDO, python="/usr/bin/python3"):
        self.proc = subprocess.Popen([*sudo, python, "-I", "-S", "-c", HELPER, SUDOERS, SUDOERS_D, backups],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        first = self._reply()
        if not first.get("ready"):
            raise Refused(first.get("error") or "root helper did not start")
        self.run_dir = first["run_dir"]

    def _reply(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            raise Refused("root helper exited")
        return json.loads(line)

    def ask(self, op: str, **fields) -> dict:
        self.proc.stdin.write(json.dumps(dict(fields, op=op)) + "\n")
        self.proc.stdin.flush()
        return self._reply()

    def close(self):
        try:
            self.ask("quit")
        except Exception:
            pass
        self.proc.wait(timeout=30)


def password_works(sudo=SUDO) -> bool:
    """After the edit: forget the cached credential, then sudo must ask for and accept William's password."""
    subprocess.run([*sudo, "-k"], check=False)
    return subprocess.run([*sudo, "true"], check=False).returncode == 0


def password_accepted(user: str) -> bool:
    """Before the edit. `sudo -k; sudo true` proves nothing while NOPASSWD is in force: it never asks (found by the
    real-sudo container test 12-19). `su` always authenticates the password through PAM."""
    return subprocess.run([SU, "-c", "true", user], check=False).returncode == 0


def nopasswd_still_works(sudo=SUDO) -> bool:
    subprocess.run([*sudo, "-k"], check=False)
    return subprocess.run([*sudo, "-n", "true"], check=False, capture_output=True).returncode == 0


def nopasswd_left(sudo=SUDO) -> list[str] | None:
    """For qfx3 check, with no password typed. [] = sudo needs a password for everything; otherwise the NOPASSWD
    lines sudo still grants, or None when it can't tell. `sudo -n true` alone misses a per-command grant such as
    `NOPASSWD: /usr/bin/systemctl`. With sudo's default listpw=any, `sudo -n -l` lists without a password exactly
    when at least one entry is NOPASSWD (real-sudo test)."""
    subprocess.run([*sudo, "-k"], check=False, capture_output=True)
    if subprocess.run([*sudo, "-n", "true"], check=False, capture_output=True).returncode == 0:
        return ["sudo -n true works without a password"]
    listed = subprocess.run([*sudo, "-n", "-l"], check=False, capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C", "LANGUAGE": "C"})
    if listed.returncode != 0:
        return [] if "password is required" in listed.stderr else None
    return [line.strip() for line in listed.stdout.splitlines() if "NOPASSWD" in line] or None


def run(user: str, backups: str, report=print, sudo=SUDO, on_start=None) -> dict:
    """Preflight, then rewrite. Returns a journal entry; raises Refused before any change.

    on_start(run_dir, files) runs before the first install, so the caller can journal where the backups are: a helper
    killed mid-run (SIGKILL, power) can't restore, and undo must still find them (review 12-19)."""
    helper = Helper(backups, sudo=sudo)
    try:
        status = helper.ask("passwd_status", user=user)
        if status.get("status") != "P":
            raise Refused(f"{user} has no usable local password (passwd -S: {status.get('status')}); PASSWD would "
                          "lock him out of sudo. Set one first (sudo passwd " + user + ").")
        if not helper.ask("check")["ok"]:
            raise Refused("visudo -c fails before any change; fix sudoers first")
        report(f"type {user}'s password once, to prove it works before anything changes:")
        if not password_accepted(user):
            raise Refused("your password did not work; nothing changed")
        files = {p: base64.b64decode(d).decode() for p, d in helper.ask("read")["files"].items()}
        groups = user_groups(user)
        plan, blocked = {}, []
        for path, text in files.items():
            new, mine, bad = classify(text, user, groups, pwd.getpwnam(user).pw_uid)
            blocked += [f"{path}: {b}" for b in bad]
            if mine:
                plan[path] = (new, mine)
        if blocked:
            raise Refused("left untouched, needs a person:\n  " + "\n  ".join(blocked))
        if not plan:
            report("no NOPASSWD line for " + user + ": nothing to change")
            return {"step": "sudoers", "changed": [], "run_dir": helper.run_dir}
        if on_start:
            on_start(helper.run_dir, sorted(plan))
        for path, (new, mine) in plan.items():
            for line in mine:
                report(f"{path}: {line}  ->  PASSWD")
            reply = helper.ask("install", path=path, data=base64.b64encode(new.encode()).decode())
            if not reply["ok"]:
                restored = helper.ask("restore")
                raise RuntimeError(f"{path}: {reply['error']}; restored {restored['ok']}")
        report("now sudo must ask for your password again (NOPASSWD is gone):")
        if nopasswd_still_works(sudo) or not password_works(sudo):
            restored = helper.ask("restore")
            raise RuntimeError("after the edit sudo did not behave (password refused or NOPASSWD still on); "
                               f"backups restored: {restored['ok']}")
        # Until this commit, any way out (Ctrl-C at a sudo prompt, a closed terminal, a crash) makes the helper
        # restore every file it changed (review 12-19: an interrupt used to leave the edit in place, unjournaled).
        if not helper.ask("commit")["ok"]:
            raise RuntimeError("root helper refused to commit; backups restored on its exit")
        return {"step": "sudoers", "changed": sorted(plan), "run_dir": helper.run_dir}
    finally:
        helper.close()


BACKUPS = "/var/backups/qfx3"   # a constant, never read from the journal


def undo(run_dir: str, sudo=SUDO, base: str = BACKUPS) -> bool:
    """Put back every backup of one run (needs William's sudo password: PASSWD is in force)."""
    # Runs as root on a path from bill's journal, which any bill process can edit (review 12-19): every check is made
    # here, in the root code. run_dir must be a root-owned dir directly under the helper's backup dir, each backup a
    # root-owned regular file, each target /etc/sudoers or a file sudo reads in /etc/sudoers.d. All checked first.
    # All or nothing (review 12-19): every backup must parse alone (visudo -cf) before anything is written; the current
    # files are snapshotted; after the replace, visudo -c must accept the whole set, else the snapshot goes back.
    ok = subprocess.run([*sudo, "/usr/bin/python3", "-I", "-S", "-c", UNDO, run_dir, base]).returncode == 0
    return ok and subprocess.run([*sudo, "/usr/sbin/visudo", "-c"], capture_output=True).returncode == 0


UNDO = r'''
import os, stat, subprocess, sys
VISUDO = "/usr/sbin/visudo"
d, base = os.path.realpath(sys.argv[1]), sys.argv[2]
ds = os.lstat(d)
if os.path.dirname(d) != base or not stat.S_ISDIR(ds.st_mode) or ds.st_uid != 0 or ds.st_mode & 0o022:
    sys.exit("qfx3 undo: refusing run dir " + d)
plan = []
for n in sorted(os.listdir(d)):
    if n.startswith("."):
        continue
    p, b = "/" + n.replace("__", "/"), os.path.join(d, n)
    bs = os.lstat(b)
    ok = p == "/etc/sudoers" or (os.path.dirname(p) == "/etc/sudoers.d" and "." not in os.path.basename(p)
                                 and not p.endswith("~"))
    if not ok or not stat.S_ISREG(bs.st_mode) or bs.st_uid != 0:
        sys.exit("qfx3 undo: refusing backup " + n)
    if subprocess.run([VISUDO, "-cf", b], capture_output=True).returncode:
        sys.exit("qfx3 undo: backup does not parse, nothing changed: " + n)
    plan.append((p, b))

def write(path, data, mode):
    tmp = path + ".qfx3-undo"   # the "." keeps sudo from reading it while it exists
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    dfd = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)

snap = {p: (open(p, "rb").read(), os.stat(p).st_mode & 0o7777) for p, _ in plan if os.path.exists(p)}
try:
    for p, b in plan:
        write(p, open(b, "rb").read(), snap[p][1] if p in snap else 0o440)
    if subprocess.run([VISUDO, "-c"], capture_output=True).returncode:
        raise RuntimeError("visudo -c rejected the restored set")
except BaseException:
    for p, _ in plan:
        if p in snap:
            write(p, *snap[p])
        elif os.path.exists(p):
            os.unlink(p)
    sys.exit("qfx3 undo: the restored set did not parse; the current files are back, nothing changed")
'''


if __name__ == "__main__":   # test driver: python3 sudoers_edit.py <user> <backups>
    try:
        print(json.dumps(run(sys.argv[1], sys.argv[2])))
    except Refused as exc:
        print("REFUSED: " + str(exc))
        sys.exit(3)
    except RuntimeError as exc:
        print("FAILED: " + str(exc))
        sys.exit(4)
