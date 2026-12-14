#!/usr/bin/env python3
"""Record this host's Refinery checkout state to state/host-reports/<host>.json."""

from __future__ import annotations

import argparse
import base64
import hashlib
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
from urllib.parse import quote

try:
    from qf_switch import is_off as _qf_is_off
except ImportError:
    _scripts_dir = Path(__file__).resolve().parent
    if (_scripts_dir / "qf_switch.py").is_file():
        sys.path.insert(0, str(_scripts_dir))
        from qf_switch import is_off as _qf_is_off
    else:
        _qf_is_off = None

from gitea_pr import GiteaAPIError, GiteaTransientError, _parse_remote_url, api_request, resolve_token

CRON_MARKER = "# uncle-j-host-report"
CRON_BEGIN = b"# >>> uncle-j-host-report"
CRON_END = b"# <<< uncle-j-host-report"
CRON_BLOCK = re.compile(
    rb"^" + CRON_BEGIN + rb"\r?\n(?:(?!^" + CRON_BEGIN + rb"\r?$).)*?^"
    + CRON_END + rb"(?:\r?\n|\Z)",
    re.MULTILINE | re.DOTALL,
)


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


MANAGED_LIST = "config/host-managed-config.txt"


def managed_entries(root: Path) -> list[str] | None:
    """Entries from config/host-managed-config.txt, or None when the list doesn't exist."""
    try:
        lines = (root / MANAGED_LIST).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    entries = [line.partition("#")[0].strip() for line in lines]
    return list(dict.fromkeys(entry for entry in entries if entry))


def config_hash(entry: str) -> str:
    """sha256 (first 12 hex) of one managed entry, or "missing" / "unreadable". Never raises."""
    try:
        if entry == "crontab":
            listing = subprocess.run(["crontab", "-l"], capture_output=True, timeout=10,
                                     stdin=subprocess.DEVNULL)
            if listing.returncode == 1 and listing.stderr.startswith(b"no crontab for "):
                return "missing"
            if listing.returncode != 0:
                return "unreadable"
            data = listing.stdout
        else:
            data = Path(os.path.expanduser(entry)).read_bytes()
    except FileNotFoundError:
        return "missing"
    except (OSError, subprocess.SubprocessError):
        return "unreadable"
    return hashlib.sha256(data).hexdigest()[:12]


def config_baseline_path(root: Path, host: str) -> Path:
    # Hashes stay local in gitignored state/, outside state/host-reports/ (healthcheck globs *.json there).
    return root / "state" / "host-config-baseline" / f"{host}.json"


def save_config_baseline(path: Path, hashes: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".", suffix=".tmp",
                                         delete=False, encoding="utf-8") as fh:
            tmp_path = Path(fh.name)
            json.dump(hashes, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def config_drift(root: Path, host: str, accept: bool = False, write: bool = True) -> dict[str, object] | None:
    """Compare managed-config hashes with this host's baseline. The report gets names only, never hashes.

    No baseline yet: the first run that may write saves one. --accept-config replaces it."""
    entries = managed_entries(root)
    if entries is None:
        return None
    hashes = {entry: config_hash(entry) for entry in entries}
    path = config_baseline_path(root, host)
    result: dict[str, object] = {"config_checked": len(hashes), "config_drift": []}
    try:
        baseline = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(baseline, dict):
            raise ValueError("baseline is not an object")
    except FileNotFoundError:
        baseline = None
    except (OSError, ValueError):
        result["config_drift"] = ["(baseline unreadable)"]
        baseline = {}
    if accept or (baseline is None and write):
        save_config_baseline(path, hashes)
        result["config_baseline"] = "accepted" if accept else "created"
        result["config_drift"] = []
        return result
    if baseline is None:
        result["config_baseline"] = "none"
        return result
    if baseline:
        result["config_drift"] = sorted(e for e, h in hashes.items() if baseline.get(e) != h)
    return result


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


def cron_lines(root: Path) -> list[str]:
    checkout = shlex.quote(str(root)).replace("%", r"\%")
    python = shlex.quote(os.path.abspath(sys.executable)).replace("%", r"\%")
    sleep = shlex.quote(os.path.abspath(shutil.which("sleep") or "/bin/sleep")).replace("%", r"\%")
    command = (
        f"cd {checkout} && {python} scripts/host_report.py --fetch --push "
        f">> state/host-report.log 2>&1 {CRON_MARKER}"
    )
    return [f"17 3 * * * {command}", f"@reboot {sleep} 180 && {command}"]


def install_cron(entries: list[str]) -> None:
    current = subprocess.run(
        ["crontab", "-l"], capture_output=True, env={**os.environ, "LC_ALL": "C"}
    )
    jobs = current.stdout
    if current.returncode:
        error = current.stderr.strip()
        if current.returncode != 1 or (error and not re.fullmatch(rb"no crontab for [^\r\n]+", error)):
            raise OSError(os.fsdecode(error) or "crontab -l failed")
        jobs = b""

    block = b"\n".join([CRON_BEGIN, *map(os.fsencode, entries), CRON_END, b""])
    matches = list(CRON_BLOCK.finditer(jobs))
    if matches:
        updated = jobs[:matches[0].start()] + block
        for match, next_match in zip(matches, matches[1:]):
            updated += jobs[match.end():next_match.start()]
        updated += jobs[matches[-1].end():]
    else:
        separator = b"\n" if jobs and not jobs.endswith(b"\n") else b""
        updated = jobs + separator + block
    if updated == jobs:
        print("cron lines already present")
        return
    subprocess.run(["crontab", "-"], input=updated, check=True)
    print("cron lines installed")


def gitea_location(root: Path) -> tuple[str, str]:
    base_url = os.environ.get("GITEA_URL", "").strip().rstrip("/")
    if not base_url:
        origin = _run_git(root, "remote", "get-url", "origin")
        if origin.returncode or not origin.stdout.strip():
            raise GiteaAPIError("unable to determine Gitea URL from git remote origin")
        base_url, _ = _parse_remote_url(origin.stdout)
    repo = os.environ.get("HOST_STATUS_REPO", "").strip() or "bill/host-status"
    return base_url, f"/api/v1/repos/{quote(repo)}"


def push_report(base_url: str, token: str, repo_path: str, report: dict[str, object], payload: str) -> None:
    host = str(report["host"])
    path = f"{repo_path}/contents/{quote(host, safe='')}.json"
    content = payload.encode("utf-8")
    for attempt in range(2):
        status, existing, _ = api_request(base_url, token, "GET", path, allow_error_status=True)
        body = {
            "content": base64.b64encode(content).decode("ascii"),
            "message": f"host-report: {host} {report['time']}",
        }
        if status == 404:
            method = "POST"
        elif status == 200:
            method = "PUT"
            sha = existing.get("sha") if isinstance(existing, dict) else None
            if not isinstance(sha, str) or not sha:
                raise GiteaAPIError("existing report has no sha")
            body["sha"] = sha
        else:
            raise GiteaAPIError(f"HTTP {status} while reading report")
        try:
            status, _, _ = api_request(base_url, token, method, path, body, allow_error_status=True)
        except (GiteaTransientError, OSError, HTTPException):
            status, stored, _ = api_request(base_url, token, "GET", path, allow_error_status=True)
            encoded = stored.get("content") if isinstance(stored, dict) else None
            if status == 200 and isinstance(encoded, str):
                try:
                    if base64.b64decode("".join(encoded.split()), validate=True) == content:
                        return
                except ValueError:
                    pass
            raise
        if 200 <= status < 300:
            return
        if status not in (409, 422) or attempt == 1:
            raise GiteaAPIError(f"HTTP {status} while writing report")


def report_reasons(data: dict[str, str], now: datetime) -> list[str]:
    try:
        report = json.loads(base64.b64decode(data["content"]))
        timestamp = datetime.fromisoformat(report["time"])
        if timestamp.utcoffset() is None:
            raise ValueError("report timestamp has no timezone")
        reasons = []
        if report["behind"] is not None and report["behind"] > 5:
            reasons.append(f"behind origin/main by {report['behind']}")
        for field in ("unpushed", "dirty"):
            if report[field] > 0:
                reasons.append(f"{field} {report[field]}")
        if now - timestamp > timedelta(days=7):
            reasons.append("report older than 7 days")
        changed = report.get("config_drift") or []
        if not isinstance(changed, list):
            raise TypeError("config_drift is not a list")
        if changed:
            reasons.append(f"config changed: {', '.join(map(str, changed))}")
        return reasons
    except (KeyError, TypeError, ValueError):
        return ["invalid report"]


def read_all(hosts: list[str], base_url: str, token: str, repo_path: str) -> None:
    now = datetime.now(timezone.utc)
    repo_checked = False
    for line in hosts:
        host = line.partition("#")[0].strip()
        if not host:
            continue
        path = f"{repo_path}/contents/{quote(host, safe='')}.json"
        try:
            status, data, _ = api_request(base_url, token, "GET", path, allow_error_status=True)
        except Exception as exc:
            message = " ".join((str(exc) or type(exc).__name__).splitlines())
            print(f"WARN {host} unreadable: {message}".replace(token, "[redacted]"))
            continue
        if status in (401, 403, 404) and not repo_checked:
            # Gitea can return 404 for a private repo the token cannot see.
            repo_status, _, _ = api_request(
                base_url, token, "GET", repo_path, allow_error_status=True
            )
            if repo_status != 200:
                raise GiteaAPIError(f"HTTP {repo_status} while reading repository")
            repo_checked = True
        if status == 200:
            reasons = report_reasons(data, now)
            summary = f"{host} WARN {', '.join(reasons)}" if reasons else f"{host} OK"
        elif status == 404:
            summary = f"{host} WARN missing"
        else:
            summary = f"WARN {host} unreadable: HTTP {status}"
        print(summary.replace(token, "[redacted]"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report host Refinery checkout state.")
    parser.add_argument("--fetch", action="store_true", help="Run git fetch -q origin main (20s timeout) first.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--print", dest="print_only", action="store_true", help="Print JSON only; write nothing.")
    modes.add_argument("--push", action="store_true", help="Save the report locally and upload it to Gitea.")
    modes.add_argument("--print-cron", action="store_true", help="Print the daily and reboot cron entries.")
    modes.add_argument("--install-cron", action="store_true", help="Install the daily and reboot cron entries.")
    modes.add_argument("--read-all", action="store_true", help="Summarize Gitea reports for config/hosts.txt.")
    modes.add_argument("--accept-config", action="store_true",
                       help="Accept this host's current managed-config hashes as its baseline, then report.")
    args = parser.parse_args(argv)

    env_root = os.environ.get("HOST_REPORT_ROOT")
    root = Path(env_root).resolve() if env_root else Path(__file__).resolve().parent.parent

    if is_off("host-report", root):
        print("switched off by state/disabled-features (host-report)")
        return 0

    if args.print_cron or args.install_cron:
        entries = cron_lines(root)
        if args.print_cron:
            print("\n".join(entries))
            return 0
        expected = root / "scripts/host_report.py"
        if Path(__file__).resolve() != expected:
            print(f"host-report: --install-cron must run from {expected}", file=sys.stderr)
            return 2
        try:
            (root / "state").mkdir(exist_ok=True)
            install_cron(entries)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"host-report: could not install cron: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.read_all:
        try:
            hosts = (root / "config/hosts.txt").read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            print("host-report: config/hosts.txt not found", file=sys.stderr)
            return 1
        except (OSError, UnicodeError) as exc:
            print(f"host-report: could not read config/hosts.txt: {exc}", file=sys.stderr)
            return 1

    token = os.environ.get("GITEA_TOKEN", "").strip() if args.push or args.read_all else ""
    try:
        if not args.read_all:
            if not _is_git_repo(root):
                if args.push:
                    raise ValueError(f"not a git repo: {root}")
                print(f"not a git repo: {root}", file=sys.stderr)
                return 2
            report = collect_report(root, do_fetch=args.fetch)
            drift = config_drift(root, str(report["host"]), accept=args.accept_config,
                                 write=not args.print_only)
            if drift is not None:
                report.update(drift)
            payload = json.dumps(report, indent=2) + "\n"
            if not args.print_only:
                write_report_atomic(root, str(report["host"]), payload)
        if args.push or args.read_all:
            base_url, repo_path = gitea_location(root)
            token = resolve_token(base_url)
            if args.read_all:
                read_all(hosts, base_url, token, repo_path)
                return 0
            push_report(base_url, token, repo_path, report, payload)
    except Exception as exc:
        if not (args.push or args.read_all):
            raise
        message = str(exc) or type(exc).__name__
        if token:
            message = message.replace(token, "[redacted]")
        print(f"host-report: {' '.join(message.splitlines())}", file=sys.stderr)
        return 2 if args.read_all else 1
    if token:
        payload = payload.replace(token, "[redacted]")
    sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
