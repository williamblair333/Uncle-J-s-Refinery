#!/usr/bin/env python3
"""Flag direct speech calls (spd-say, espeak, festival, paplay, aplay, pw-play) in William's repos.

Projects speak to William through `qf-voice [--id X] -- TEXT` or scripts/qf-alert.sh, so the voice is set once
in ~/.config/qf-voice/config.toml. This scans the tracked shell, Python, justfile, Makefile and .service files of
every repo in config/qf-drift-repos.txt (under /opt/proj) and prints each command use as repo:path:line: text.
Only command use counts: a command position in shell, or a quoted argv/program string in Python. Prose, URLs and
comment lines don't, and test files (tests/, test/, test_*.py, *_test.py) are skipped because they stub fake
programs. config/speech-guard-allow.txt lists what may call them (a repo, or repo:path).

Exit 0 clean, 1 hits found, 2 usage or config error. Read-only. `just doctor` runs it (check speech-guard).
Env: SPEECH_GUARD_ROOT, SPEECH_GUARD_REPOS_FILE, SPEECH_GUARD_ALLOW_FILE override the defaults.
"""

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CMDS = r"(?:spd-say|espeak-ng|espeak|festival|paplay|aplay|pw-play)"
_SEP = r"(?:^|[;&|({`]|\$\(|\b(?:then|do|else)\b)"
_WRAP = r"(?:\s*(?:sudo|exec|nohup|nice|command(?:\s+-v)?|which|type\s+-P|timeout\s+\S+|env(?:\s+-u\s+\S+|\s+\w+=\S*)*)\b)*"
SHELL_RE = re.compile(_SEP + r"\s*" + _WRAP + r"\s*[\"']?" + CMDS + r"(?=$|[\s\"';)|&])")
PY_RE = re.compile(r"([\"'])" + CMDS + r"(?=\1|\s)")
NAME_RE = re.compile(r"[A-Za-z0-9._-]+")
SHELL_NAMES = {"justfile", "Justfile", "Makefile", "makefile"}
SHELL_SUFFIXES = {".sh", ".bash", ".service"}


def entries(path: Path) -> list[str]:
    return [s for s in (line.split("#", 1)[0].strip() for line in path.read_text().splitlines()) if s]


def pattern_for(rel: str) -> re.Pattern | None:
    p = Path(rel)
    if {"tests", "test"} & set(p.parts[:-1]) or p.name.startswith("test_") or p.stem.endswith("_test"):
        return None   # tests stub fake spd-say/espeak programs; they don't speak
    if p.suffix == ".py":
        return PY_RE
    if p.suffix in SHELL_SUFFIXES or p.name in SHELL_NAMES:
        return SHELL_RE
    return None


def scan(repo: Path, name: str, allow: set[str]) -> list[str]:
    files = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"], capture_output=True, check=True).stdout
    hits = []
    for rel in sorted(f for f in files.decode("utf-8", "replace").split("\0") if f):
        regex = pattern_for(rel)
        if regex is None or f"{name}:{rel}" in allow or not (repo / rel).is_file():
            continue
        try:
            text = (repo / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if not line.lstrip().startswith("#") and regex.search(line):
                hits.append(f"{name}:{rel}:{number}: {line.strip()[:160]}")
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=os.environ.get("SPEECH_GUARD_ROOT", "/opt/proj"))
    parser.add_argument("--repos-file", default=os.environ.get("SPEECH_GUARD_REPOS_FILE",
                                                               str(ROOT / "config/qf-drift-repos.txt")))
    parser.add_argument("--allow-file", default=os.environ.get("SPEECH_GUARD_ALLOW_FILE",
                                                               str(ROOT / "config/speech-guard-allow.txt")))
    parser.add_argument("--repo-path", help="scan this one checkout instead of the list (CI)")
    parser.add_argument("--name", help="the repo name --repo-path is checked as (for the allowlist)")
    args = parser.parse_args(argv)
    try:
        allow = set(entries(Path(args.allow_file)))
        if args.repo_path:
            targets = [(args.name or Path(args.repo_path).name, Path(args.repo_path))]
        else:
            targets = [(n, Path(args.root) / n) for n in entries(Path(args.repos_file))]
    except OSError as error:
        print(f"speech-guard: can't read config: {error}", file=sys.stderr)
        return 2
    bad = [n for n, _ in targets if not NAME_RE.fullmatch(n) or n in {".", ".."}]
    if bad:
        print(f"speech-guard: bad repo name(s): {', '.join(bad)}", file=sys.stderr)
        return 2

    hits, skipped, scanned = [], [], 0
    for name, repo in targets:
        if name in allow:
            continue
        if not (repo / ".git").exists():
            skipped.append(name)
            continue
        try:
            hits += scan(repo, name, allow)
        except subprocess.CalledProcessError:
            skipped.append(name)
            continue
        scanned += 1
    for hit in hits:
        print(hit)
    if skipped:
        print(f"skipped {len(skipped)} repo(s) not on this host: {', '.join(skipped)}")
    if hits:
        print(f"FOUND {len(hits)} direct speech call(s): use `qf-voice [--id X] -- TEXT` or scripts/qf-alert.sh, "
              f"or add the file to {args.allow_file}")
        return 1
    print(f"OK no direct speech calls in {scanned} repo(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
