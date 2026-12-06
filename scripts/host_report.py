#!/usr/bin/env python3
"""Record this host's Refinery checkout state to state/host-reports/<host>.json."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

try:
    from qf_switch import is_off as _qf_is_off
except ImportError:
    _scripts_dir = Path(__file__).resolve().parent
    if (_scripts_dir / "qf_switch.py").is_file():
        sys.path.insert(0, str(_scripts_dir))
        from qf_switch import is_off as _qf_is_off
    else:
        _qf_is_off = None


def is_off(tag: str, root: Path) -> bool:
    """Return True when root/state/disabled-features has a stripped line equal to tag."""
    if _qf_is_off is not None:
        return _qf_is_off(tag, root)
    try:
        text = (root / "state/disabled-features").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    return any(line.strip() == tag for line in text.splitlines())


def _run_git(root: Path, *args: str, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _is_git_repo(root: Path) -> bool:
    if not root.is_dir():
        return False
    res = _run_git(root, "rev-parse", "--is-inside-work-tree")
    return res.returncode == 0 and res.stdout.strip() == "true"


def collect_report(root: Path, do_fetch: bool = False) -> dict[str, object]:
    """Collect git checkout state for root."""
    fetch_status: str | None = None
    if do_fetch:
        try:
            fetch_res = _run_git(root, "fetch", "-q", "origin", "main", timeout=20)
            fetch_status = "ok" if fetch_res.returncode == 0 else "failed"
        except (subprocess.TimeoutExpired, OSError):
            fetch_status = "failed"

    head_res = _run_git(root, "rev-parse", "--short", "HEAD")
    head = head_res.stdout.strip() if head_res.returncode == 0 else ""

    branch_res = _run_git(root, "rev-parse", "--abbrev-ref", "HEAD")
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""

    behind: int | None = None
    ahead: int | None = None
    lr_res = _run_git(root, "rev-list", "--left-right", "--count", "origin/main...HEAD")
    if lr_res.returncode == 0:
        parts = lr_res.stdout.strip().split()
        if len(parts) == 2:
            behind = int(parts[0])
            ahead = int(parts[1])

    as_of_res = _run_git(root, "log", "-1", "--format=%cI", "origin/main")
    origin_main_as_of = as_of_res.stdout.strip() if as_of_res.returncode == 0 else None

    status_res = _run_git(root, "status", "--porcelain")
    dirty = 0
    if status_res.returncode == 0:
        dirty = sum(
            1
            for line in status_res.stdout.splitlines()
            if line and not line.startswith("?? ")
        )

    unpushed = 0
    upstream_res = _run_git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if upstream_res.returncode == 0:
        unpushed_res = _run_git(root, "rev-list", "--count", "@{u}..HEAD")
        if unpushed_res.returncode == 0:
            unpushed = int(unpushed_res.stdout.strip())

    report: dict[str, object] = {
        "host": socket.gethostname(),
        "head": head,
        "branch": branch,
        "time": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "behind": behind,
        "ahead": ahead,
        "origin_main_as_of": origin_main_as_of,
        "dirty": dirty,
        "unpushed": unpushed,
    }
    if fetch_status is not None:
        report["fetch"] = fetch_status
    return report


def write_report_atomic(root: Path, host: str, payload: str) -> Path:
    """Write payload to state/host-reports/<host>.json atomically."""
    report_dir = root / "state" / "host-reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    target = report_dir / f"{host}.json"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=report_dir,
            prefix=f".{host}.",
            suffix=".tmp",
            delete=False,
            encoding="utf-8",
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(payload)
        os.replace(tmp_path, target)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report host Refinery checkout state.")
    parser.add_argument("--fetch", action="store_true", help="Run git fetch -q origin main (20s timeout) first.")
    parser.add_argument("--print", dest="print_only", action="store_true", help="Print JSON only; write nothing.")
    args = parser.parse_args(argv)

    env_root = os.environ.get("HOST_REPORT_ROOT")
    root = Path(env_root).resolve() if env_root else Path(__file__).resolve().parent.parent

    if is_off("host-report", root):
        print("switched off by state/disabled-features (host-report)")
        return 0

    if not _is_git_repo(root):
        print(f"not a git repo: {root}", file=sys.stderr)
        return 2

    report = collect_report(root, do_fetch=args.fetch)
    payload = json.dumps(report, indent=2) + "\n"
    if not args.print_only:
        write_report_atomic(root, str(report["host"]), payload)
    sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
