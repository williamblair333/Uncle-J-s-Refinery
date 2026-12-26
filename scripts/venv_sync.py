#!/usr/bin/env python3
"""Nightly: bring this machine's .venv up to the uv.lock that is merged and checked out.

The nightly upgrade runs in another account's clone and only opens a PR for uv.lock, so
after the merge nothing installed the new versions here. When something changed, this job
also rebuilds the code index in full (new versions parse differently) and runs the recall
bench. If a server doesn't start after the sync, the previous versions go back in.

An unfinished run leaves state/venv-sync-pending.json, and the next run finishes it.
Exit codes: 0 done, nothing to do or skipped; 1 failed (also sent to Telegram).
Off switch: a line uncle-j-venv-sync in state/disabled-features.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

TAG = "uncle-j-venv-sync"
ROOT = Path(os.environ.get("QF_VENV_SYNC_ROOT") or Path(__file__).resolve().parents[1])
SERVERS = ("jcodemunch-mcp", "jdatamunch-mcp", "jdocmunch-mcp")
WATCHERS = ("jcodemunch-watch", "jdocmunch-watch")
STALE_LOCK_SECONDS = 2 * 3600
CHANGE = re.compile(r"^ ([-+]) ([A-Za-z0-9_.\-]+)(?:==(\S+))?(?: \(from (\S+)\)| @ (\S+))?$", re.M)
# The command line has no full-rebuild switch. This is its own call plus incremental=False;
# nothing is deleted first, so a failure leaves the old index in place.
REBUILD = """
import json, os, sys
from pathlib import Path
from jcodemunch_mcp.security import get_cli_folder_cap
from jcodemunch_mcp.tools.index_folder import index_folder
root = sys.argv[1]
cap, key = get_cli_folder_cap(repo=str(Path(root).resolve()))
result = index_folder(path=root, max_folder_files=cap, cap_key=key, use_ai_summaries=False,
                      storage_path=os.environ.get("CODE_INDEX_PATH"), identity_mode="config",
                      incremental=False)
print(json.dumps({k: v for k, v in result.items() if not isinstance(v, (list, dict))}))
sys.exit(0 if result.get("success") else 1)
"""


class Failed(Exception):
    pass


def log(message: str) -> None:
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}", flush=True)


def run(cmd: list[str], timeout: int) -> tuple[int, str]:
    """Exit code and output; a program that is missing or too slow counts as failed."""
    try:
        done = subprocess.run(cmd, cwd=ROOT, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 124, str(error)
    return done.returncode, done.stdout


def tail(text: str) -> str:
    return text.strip()[-600:]


def alert(message: str) -> None:
    log(message)
    script = 'set -a; [ -f .env ] && . ./.env; set +a; . lib/notify.sh; notify_send_text "$1"'
    safe = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    code, out = run(["bash", "-c", script, "venv-sync", safe], 60)
    if code:
        log(f"Telegram message failed: {tail(out)}")


def sync_args() -> list[str]:
    """--inexact: a plain sync removes packages outside the lock's default groups. The Langfuse SDK is in the group
    "tracing", which uv updates only when it's named, so name it where the SDK is installed."""
    tracing = any(ROOT.glob(".venv/lib/python*/site-packages/langfuse-*.dist-info"))
    return ["sync", "--inexact", "--frozen", *(["--group", "tracing"] if tracing else [])]


def uv() -> str:
    own = ROOT / ".venv/bin/uv"
    return str(own) if own.exists() else "uv"


def why_not() -> str:
    """A reason to leave the venv alone tonight, or an empty string."""
    code, branch = run(["git", "branch", "--show-current"], 30)
    if code or branch.strip() != "main":
        return f"the checkout is on {branch.strip() or 'no branch'}, not main"
    if run(["git", "diff", "--quiet", "HEAD", "--", "uv.lock", "pyproject.toml"], 30)[0]:
        return "uv.lock or pyproject.toml has changes that aren't committed"
    return ""


def previous_specs(output: str) -> list[str]:
    """What to install to undo the change uv printed."""
    specs = []
    for sign, name, version, source, _ in CHANGE.findall(output):
        if sign == "-" and (source or version):
            specs.append(f"{name} @ {source}" if source else f"{name}=={version}")
    return specs


def servers_start() -> str:
    """The first server that doesn't start, with its output, or an empty string."""
    for name in SERVERS:
        code, out = run([str(ROOT / ".venv/bin" / name), "--version"], 120)
        if code:
            return f"{name} doesn't start: {tail(out)}"
    return ""


def put_back(specs: list[str]) -> str:
    if not specs:
        return "There was no earlier version to put back."
    python = str(ROOT / ".venv/bin/python")
    code, out = run([uv(), "pip", "install", "--python", python, "--no-deps", *specs], 1200)
    problem = tail(out) if code else servers_start()
    if problem:
        return f"Putting the earlier versions back failed too: {problem}"
    return "The earlier versions are back in."


def install(pending: Path) -> list[str]:
    """Sync if needed. Returns the changed packages, with those of an unfinished run."""
    unfinished = json.loads(pending.read_text()) if pending.exists() else []
    code, out = run([uv(), *sync_args(), "--check"], 300)
    if code == 0:
        problem = servers_start()  # last night may have ended because one didn't
        if problem:
            raise Failed(problem)
        return unfinished
    changed = {m[1] for m in CHANGE.findall(out)}
    if code != 1 or not changed:
        raise Failed(f"uv couldn't compare the venv with uv.lock: {tail(out)}")
    todo = sorted({*changed, *unfinished})
    pending.write_text(json.dumps(todo) + "\n")
    log(f"installing: {', '.join(sorted(changed))}")
    code, sync_out = run([uv(), *sync_args()], 1200)
    problem = f"uv sync failed: {tail(sync_out)}" if code else servers_start()
    if problem:
        raise Failed(f"{problem}\n{put_back(previous_specs(out))}")
    log(tail(sync_out))
    return todo


def rebuild_index() -> None:
    log("rebuilding the code index in full")
    code, out = run([str(ROOT / ".venv/bin/python"), "-c", REBUILD, str(ROOT)], 1800)
    if code:
        raise Failed(f"the full code index rebuild failed; the old index is still there: {tail(out)}")
    log(tail(out))


def recall_bench() -> None:
    disabled = ROOT / "state/disabled-features"
    if disabled.exists() and "recall-bench" in disabled.read_text().splitlines():
        log("recall bench switched off by state/disabled-features (recall-bench)")
        return
    bench = [sys.executable, str(ROOT / "scripts/recall_bench.py")]
    code, out = run([*bench, "run", "--record-history"], 1800)
    log(out.strip())
    if code > 1 or not re.search(r"^history: recorded \d{4}-\d\d-\d\d$", out, re.M):
        raise Failed(f"the recall bench failed (exit {code}): {tail(out)}")
    code, out = run([*bench, "compare"], 300)
    if code == 3:
        alert(f"Search quality is below its limit, measured after the nightly update.\n{tail(out)}")
    elif code:
        raise Failed(f"the recall comparison failed (exit {code}): {tail(out)}")
    else:
        log(out.strip())


def work() -> None:
    pending = ROOT / "state/venv-sync-pending.json"
    if not pending.exists() and run([uv(), *sync_args(), "--check"], 300)[0] == 0:
        log("the venv matches uv.lock")
        return
    watchers = [w for w in WATCHERS
                if run(["systemctl", "--user", "is-enabled", "--quiet", w], 30)[0] == 0]
    if watchers:
        run(["systemctl", "--user", "stop", *watchers], 120)
    try:
        if "jcodemunch-mcp" in install(pending):
            rebuild_index()
    finally:
        # Enabled, not active: a watcher that failed to start last night gets another try.
        code, out = run(["systemctl", "--user", "start", *watchers], 120) if watchers else (0, "")
        if code:
            alert(f"The index watchers didn't start again after the nightly update: {tail(out)}")
    if code:
        raise Failed("the index watchers are stopped")
    recall_bench()
    pending.unlink(missing_ok=True)
    log("done")


def take_lock(lock: Path) -> bool:
    try:
        if lock.is_dir() and time.time() - lock.stat().st_mtime > STALE_LOCK_SECONDS:
            log(f"removing a lock older than two hours: {lock}")
            lock.rmdir()
        lock.mkdir()
    except FileExistsError:
        return False
    return True


def main() -> int:
    disabled = ROOT / "state/disabled-features"
    if disabled.exists() and TAG in disabled.read_text().splitlines():
        print(f"switched off by state/disabled-features ({TAG})")
        return 0
    os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")  # cron doesn't set it
    reason = why_not()
    if reason:
        log(f"skipped: {reason}")
        return 0
    # The same lock as the background upgrade in session-start-autofix.sh.
    lock = Path(os.environ.get("TMPDIR") or "/tmp") / "uncle-j-uv-upgrade.lock.d"
    if not take_lock(lock):
        log("skipped: another upgrade is running")
        return 0
    try:
        work()
    except Failed as error:
        alert(f"The nightly update of the search tools failed.\n{error}")
        return 1
    finally:
        lock.rmdir()
    return 0


if __name__ == "__main__":
    sys.exit(main())
