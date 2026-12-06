#!/usr/bin/env python3
"""Scan every tracked file for credentials, and print where without printing what.

STANDARDS secrets-out-of-tree: "No credential is tracked in git, and a scan of tracked files runs in CI".
The PR gate (docs/quality-framework/gates/leak_scan.py) checks only the lines a diff adds; this checks the
whole tree, with the same named patterns, so a pattern added there covers both. It reports path:line and the
pattern's name, never the matched text. Known fixture files are listed by exact path, each with a reason, in
config/leak-scan-allow.txt. (Named "leak", not "secret": .gitignore ignores *secret* paths.)

  python3 scripts/tracked_leak_scan.py [--root DIR]     exit 0 clean, 1 findings, 2 setup error
"""
import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 2 * 1024 * 1024


def load_patterns(root):
    sys.path.insert(0, str(root / "docs/quality-framework/gates"))
    from leak_scan import PATTERNS  # noqa: E402 (the gate owns the pattern list)
    return PATTERNS


def allowed_paths(root):
    path = root / "config/leak-scan-allow.txt"
    if not path.is_file():
        return set()
    allowed = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry:
            allowed.add(entry)
    return allowed


def tracked_files(root):
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True).stdout
    return [name for name in out.decode("utf-8", errors="surrogateescape").split("\0") if name]


def scan(root, patterns, allowed):
    findings, scanned, skipped = [], 0, 0
    for name in tracked_files(root):
        if name in allowed:
            continue
        path = root / name
        try:
            if not path.is_file() or path.stat().st_size > MAX_BYTES:
                skipped += 1
                continue
            data = path.read_bytes()
        except OSError:
            skipped += 1
            continue
        if b"\0" in data:
            skipped += 1
            continue
        scanned += 1
        for number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            for label, pattern in patterns:
                if pattern.search(line):
                    findings.append(f"{name}:{number} {label}")
    return findings, scanned, skipped


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        patterns = load_patterns(ROOT)
        findings, scanned, skipped = scan(root, patterns, allowed_paths(root))
    except (OSError, subprocess.CalledProcessError, ImportError) as exc:
        print(f"leak scan: setup failed ({type(exc).__name__})", file=sys.stderr)
        return 2
    for finding in findings:
        print(finding)
    print(f"leak scan: {scanned} tracked files scanned, {skipped} skipped (binary, over 2 MB or unreadable), "
          f"{len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
