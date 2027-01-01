#!/usr/bin/env python3
"""Record this host's Refinery checkout state to state/host-reports/<host>.json."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time

try:
    from qf_switch import is_off as _qf_is_off
except ImportError:
    _scripts_dir = Path(__file__).resolve().parent
    if (_scripts_dir / "qf_switch.py").is_file():
        sys.path.insert(0, str(_scripts_dir))
        from qf_switch import is_off as _qf_is_off
    else:
        _qf_is_off = None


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


def save_state_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".", suffix=".tmp",
                                         delete=False, encoding="utf-8") as fh:
            tmp_path = Path(fh.name)
            json.dump(data, fh, indent=2, sort_keys=True)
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
        save_state_json(path, hashes)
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
        f"cd {checkout} && {python} scripts/host_report.py --fetch --collect "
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


HOST_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}")
SSH_TIMEOUT = 40
MAX_REPORT = 64 * 1024
REMOTE_COMMAND = "cd /opt/proj/Uncle-J-s-Refinery && python3 scripts/host_report.py --print --fetch"


def read_remote(name: str) -> bytes:
    command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "--", name, REMOTE_COMMAND]
    deadline = time.monotonic() + SSH_TIMEOUT
    data = bytearray()
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise TimeoutError("SSH timeout")
                    chunk = os.read(proc.stdout.fileno(), MAX_REPORT + 1 - len(data))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > MAX_REPORT:
                        raise ValueError("output exceeds 64 KiB")
            status = proc.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise TimeoutError("SSH timeout") from None
        finally:
            if proc.poll() is None:
                proc.kill()
    if status:
        reason = {
            255: "SSH connection failed",
            1: "checkout unavailable or report failed",
            2: "missing checkout, missing script or unsupported flags",
            127: "remote command unavailable",
        }.get(status, "remote command failed")
        raise ValueError(f"{reason} (exit {status})")
    return bytes(data)


def validate_report(raw: bytes, local: str) -> dict:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("invalid JSON from remote script") from None
    if not isinstance(data, dict):
        raise ValueError("expected one JSON object")
    host = data.get("host")
    if not isinstance(host, str) or not HOST_NAME.fullmatch(host):
        raise ValueError("invalid reported hostname")
    if host.lower() == local.lower():
        raise ValueError("report claims local hostname")

    def valid_text(value, limit):
        return isinstance(value, str) and len(value) <= limit and value.isprintable()

    result = {"host": host}
    for key, limit in (("head", 64), ("branch", 256), ("time", 48), ("origin_main_as_of", 48)):
        if key == "origin_main_as_of" and key not in data:
            continue
        value = data.get(key)
        if not (key == "origin_main_as_of" and value is None) and not valid_text(value, limit):
            raise ValueError(f"invalid {key}")
        result[key] = value
    try:
        datetime.fromisoformat(result["time"].replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("invalid report time") from None
    for key in ("behind", "ahead", "dirty", "unpushed", "config_checked"):
        if key in ("ahead", "config_checked") and key not in data:
            continue
        value = data.get(key)
        if key in ("behind", "ahead") and key in data and value is None:
            result[key] = None
        elif type(value) is int and 0 <= value <= 2**31 - 1:
            result[key] = value
        else:
            raise ValueError(f"invalid {key}")
    for key, choices in (("fetch", ("ok", "failed")), ("config_baseline", ("none", "created", "accepted"))):
        if key in data and data[key] in choices:
            result[key] = data[key]
    drift = data.get("config_drift")
    if isinstance(drift, list) and len(drift) <= 128 and all(valid_text(s, 256) for s in drift):
        result["config_drift"] = drift
    return result


def summarize(report: dict) -> None:
    print("{host} {head} behind={behind} dirty={dirty} unpushed={unpushed}".format_map(report))


def load_state_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def collect_hosts(root: Path, local: str) -> None:
    """Save each listed host's report, and in state/host-collect.json when each name last answered.

    Without that file a listed host that never answered leaves no trace for healthcheck.sh."""
    try:
        lines = (root / "config/hosts.txt").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        print(f"WARN config/hosts.txt: {exc}")
        return
    saved = {}
    status_path = root / "state" / "host-collect.json"
    previous = load_state_json(status_path)
    status = {}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with ThreadPoolExecutor() as pool:
        pending = {}
        for line in lines:
            name = line.partition("#")[0].strip()
            if not name or name.lower() == local.lower() or name in pending:
                continue
            if not HOST_NAME.fullmatch(name):
                print(f"WARN {name[:80]!a}: invalid SSH hostname")
                continue
            pending[name] = pool.submit(read_remote, name)

        listed = {name.lower() for name in pending}
        # Serialize writes in config order so the first successful alias wins.
        for name, future in pending.items():
            old = previous.get(name)
            if not isinstance(old, dict):
                # First run, or the file was lost: a saved report proves the host answered before.
                old = {"last_ok": load_state_json(root / "state/host-reports" / f"{name}.json").get("time")}
            status[name] = {"since": old.get("since") or now, "last_try": now,
                            "last_ok": old.get("last_ok"), "error": None}
            try:
                report = validate_report(future.result(), local)
                host = report["host"]
                if name.lower() != host.lower() and host.lower() in listed:
                    status[name]["same_as"] = host   # also when the host's own name doesn't answer today
                if host.lower() in saved:
                    print(f"{name} alias for {host}, already collected via {saved[host.lower()]}")
                    status[name]["last_ok"] = now
                    # Two listed names, one machine: the one that isn't its hostname hides a host nobody reached.
                    other = name if name.lower() != host.lower() else saved[host.lower()]
                    status[other]["same_as"] = host
                    continue
                write_report_atomic(root, host, json.dumps(report, indent=2) + "\n")
                saved[host.lower()] = name
                status[name]["last_ok"] = now
                summarize(report)
            except (OSError, ValueError) as exc:
                print(f"WARN {name}: {exc}")
                status[name]["error"] = str(exc)
                # A machine that is off says nothing about where its name leads: keep what was known.
                if old.get("same_as") and str(old["same_as"]).lower() in listed:
                    status[name]["same_as"] = old["same_as"]
    try:
        save_state_json(status_path, status)
    except OSError as exc:
        print(f"WARN state/host-collect.json: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report host Refinery checkout state.")
    parser.add_argument("--fetch", action="store_true", help="Run git fetch -q origin main (20s timeout) first.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--print", dest="print_only", action="store_true", help="Print JSON only; write nothing.")
    modes.add_argument("--collect", action="store_true", help="Save local and remote reports over SSH.")
    modes.add_argument("--print-cron", action="store_true", help="Print the daily and reboot cron entries.")
    modes.add_argument("--install-cron", action="store_true", help="Install the daily and reboot cron entries.")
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

    try:
        if not _is_git_repo(root):
            print(f"not a git repo: {root}", file=sys.stderr)
            return 1 if args.collect else 2
        report = collect_report(root, do_fetch=args.fetch)
        local = str(report["host"])
        drift = config_drift(root, local, accept=args.accept_config, write=not args.print_only)
        if drift is not None:
            report.update(drift)
        payload = json.dumps(report, indent=2) + "\n"
        if not args.print_only:
            write_report_atomic(root, local, payload)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"host-report: {exc}", file=sys.stderr)
        return 1
    if args.collect:
        summarize(report)
        collect_hosts(root, local)
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
