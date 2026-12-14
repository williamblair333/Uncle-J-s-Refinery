#!/usr/bin/env python3
"""Dry run of the retirement checklist (docs/RETIREMENT.md) for one project. Read-only: it changes nothing.

Each item prints DONE, TODO, MANUAL (can't be checked from here) or UNKNOWN (the check couldn't run).
Exit 0 when nothing is TODO, 1 when something is, 2 on bad arguments.
Lines that mention the project are reported by source and line number only, never their text:
crontab and unit lines can carry secrets in their arguments.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

UNIT_DIRS = ("~/.config/systemd/user", "/etc/systemd/system")
MEMORY_DIR = "~/.uncle-j-memory/memory"
RETIRED_MARKERS = ("## retired", "status: retired")


def mentions(text: str, needles: list[str]) -> list[int]:
    return [n for n, line in enumerate(text.splitlines(), 1)
            if not line.lstrip().startswith("#") and any(needle in line for needle in needles)]


def check_crontab(needles: list[str], listing: str | None = None) -> tuple[str, str]:
    if listing is None:
        try:
            result = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10,
                                    stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as exc:
            return "UNKNOWN", f"crontab -l failed ({type(exc).__name__})"
        if result.returncode == 1 and result.stderr.startswith("no crontab for "):
            return "DONE", "no crontab"
        if result.returncode != 0:
            return "UNKNOWN", f"crontab -l exited {result.returncode}"
        listing = result.stdout
    lines = mentions(listing, needles)
    if lines:
        return "TODO", f"crontab lines {', '.join(map(str, lines))} still mention the project"
    return "DONE", "no crontab line mentions the project"


def check_units(needles: list[str], dirs: tuple[str, ...] = UNIT_DIRS) -> tuple[str, str]:
    found, unreadable = [], []
    for directory in dirs:
        root = Path(os.path.expanduser(directory))
        if not root.is_dir():
            continue
        for unit in sorted(root.glob("*.*")):
            if unit.suffix not in {".service", ".timer", ".path", ".socket"} or not unit.is_file():
                continue
            try:
                if mentions(unit.read_text(encoding="utf-8", errors="replace"), needles):
                    found.append(unit.name)
            except OSError:
                unreadable.append(unit.name)
    if found:
        return "TODO", f"units still mention the project: {', '.join(found)} (stop, disable, remove)"
    if unreadable:
        return "UNKNOWN", f"could not read {len(unreadable)} unit file(s)"
    return "DONE", "no systemd unit or timer mentions the project"


def check_handoff(project: Path) -> tuple[str, str]:
    handoff = project / "HANDOFF.md"
    try:
        text = handoff.read_text(encoding="utf-8").lower()
    except FileNotFoundError:
        return "TODO", "no HANDOFF.md: add one with a '## Retired' section"
    except OSError:
        return "UNKNOWN", "HANDOFF.md unreadable"
    if any(marker in text for marker in RETIRED_MARKERS):
        return "DONE", "HANDOFF.md says the project is retired"
    return "TODO", "HANDOFF.md has no '## Retired' section (date, why, where things went)"


def check_memory_note(name: str, memory: str = MEMORY_DIR) -> tuple[str, str]:
    note = Path(os.path.expanduser(memory)) / f"retired-{name}.md"
    if note.is_file() and note.stat().st_size > 0:
        return "DONE", f"memweave note {note.name} exists"
    return "TODO", f"write the memweave note {note.name} (what it was, why retired, where its pieces went)"


def check_repo(project: Path, fetch=None) -> tuple[str, str]:
    """Is the Gitea repo archived? fetch(base, token, path) -> (status, data) is injectable for tests."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from gitea_pr import _parse_remote_url, api_request, resolve_token
        remote = subprocess.run(["git", "-C", str(project), "remote", "get-url", "origin"],
                                capture_output=True, text=True, timeout=10)
        if remote.returncode != 0:
            return "UNKNOWN", "no origin remote"
        base, repo = _parse_remote_url(remote.stdout.strip())
        if fetch is None:
            token = resolve_token(base)

            def fetch(base, token, path):
                status, data, _ = api_request(base, token, "GET", path, allow_error_status=True)
                return status, data
        else:
            token = ""
        status, data = fetch(base, token, f"/api/v1/repos/{repo}")
    except Exception as exc:  # the forge is on-demand: report, don't fail the dry run
        return "UNKNOWN", f"Gitea check failed ({type(exc).__name__})"
    if status != 200 or not isinstance(data, dict):
        return "UNKNOWN", f"Gitea answered HTTP {status}"
    if data.get("archived"):
        return "DONE", f"{repo} is archived on Gitea"
    return "TODO", f"archive {repo} on Gitea (Settings > Danger Zone > Archive, or PATCH archived=true)"


def report(project: Path, name: str, skip_forge: bool = False) -> list[tuple[str, str, str]]:
    needles = [str(project), name] if len(name) >= 4 else [str(project)]
    items = [
        ("repo archived", *(("UNKNOWN", "skipped (--no-forge)") if skip_forge else check_repo(project))),
        ("crontab", *check_crontab(needles)),
        ("timers and units", *check_units(needles)),
        ("tokens revoked", "MANUAL", "can't be checked from here: revoke each token and key the project "
                                     "used (docs/RETIREMENT.md lists where to look)"),
        ("HANDOFF updated", *check_handoff(project)),
        ("memweave note", *check_memory_note(name)),
    ]
    return items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", required=True,
                        help="dry run (the only mode): list what is done and what is left")
    parser.add_argument("project", help="the project's checkout directory")
    parser.add_argument("--name", help="project name for matching (default: the directory name)")
    parser.add_argument("--no-forge", action="store_true", help="skip the Gitea archived check")
    args = parser.parse_args(argv)
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        print(f"retire: not a directory: {project}", file=sys.stderr)
        return 2
    name = args.name or project.name
    items = report(project, name, skip_forge=args.no_forge)
    for label, state, detail in items:
        print(f"{state:7} {label}: {detail}")
    todo = sum(state == "TODO" for _, state, _ in items)
    print(f"retire --check {name}: {todo} to do (dry run; nothing was changed)")
    return 1 if todo else 0


if __name__ == "__main__":
    raise SystemExit(main())
