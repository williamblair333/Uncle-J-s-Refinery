"""qfx3 step 2: remove bill's stored Gitea credential, through git's own credential interface.

`git credential fill` reads the stored entry (into a 0600 backup for undo), `git credential reject` erases it from
every configured helper (store, cache, libsecret alike), and a second fill must then come back without a password.
Undo is `git credential approve` from the backup. No credential file is named or parsed here.

Only the host and a masked username are ever printed. The backup holds the secret exactly as the store did; the
README says to delete it after `qfx3 revoke`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

# Never prompt: with no stored entry, fill must fail rather than ask on the terminal.
QUIET = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false", "SSH_ASKPASS": "/bin/false"}


def _git_credential(action: str, fields: dict, env=None) -> dict:
    data = "".join(f"{k}={v}\n" for k, v in fields.items()) + "\n"
    run_env = dict(os.environ if env is None else env, **QUIET)
    out = subprocess.run(["/usr/bin/git", "credential", action], input=data, capture_output=True, text=True,
                         env=run_env)   # absolute: PATH may start with an agent-writable ~/.local/bin (review 12-19)
    if action != "fill":
        if out.returncode:
            raise RuntimeError(f"git credential {action} failed (exit {out.returncode})")
        return {}
    return dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line) if out.returncode == 0 else {}


def mask(user: str) -> str:
    return (user[:2] + "***") if user else "(none)"


def lookup(host: str, env=None) -> dict:
    """The stored entry for https://<host>, or {} (never prompts)."""
    got = _git_credential("fill", {"protocol": "https", "host": host}, env)
    return got if got.get("password") else {}


def remove(hosts: list[str], backup: Path, report=print, env=None) -> dict:
    """Back up then erase each host's entry; verify it is gone. Returns the journal entry."""
    found = []
    for host in hosts:
        entry = lookup(host, env)
        if entry:
            found.append({k: entry[k] for k in ("protocol", "host", "username", "password", "path") if k in entry})
            report(f"stored credential: {host} user {mask(entry.get('username', ''))}")
        else:
            report(f"stored credential: {host} none")
    if not found:
        return {"step": "credential", "removed": [], "backup": None}
    backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(found, f)
    try:
        for entry in found:
            _git_credential("reject", entry, env)
    except BaseException:   # host 2 failing after host 1 was erased: put all back, so the journal stays true
        undo(backup, env)
        raise
    left =[e["host"] for e in found if lookup(e["host"], env)]
    if left:
        undo(backup, env)
        raise RuntimeError(f"still stored after reject: {', '.join(left)}; restored from the backup")
    for entry in found:
        report(f"removed: {entry['host']} user {mask(entry.get('username', ''))}")
    return {"step": "credential", "removed": [e["host"] for e in found], "backup": str(backup)}


def undo(backup: Path, env=None) -> list[str]:
    entries = json.loads(Path(backup).read_text())
    for entry in entries:
        _git_credential("approve", entry, env)
    return [e["host"] for e in entries if lookup(e["host"], env)]
