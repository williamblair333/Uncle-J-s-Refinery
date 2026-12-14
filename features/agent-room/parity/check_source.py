#!/usr/bin/env python3
"""Run a read-only parity check from the repository root."""

import argparse
from pathlib import Path
import re
import runpy
import subprocess

REPO = Path(__file__).resolve().parents[3]


def lookup():
    for_agy = runpy.run_path(str(REPO / "features/antigravity/apply_permissions.py"))["for_agy"]
    print(for_agy({
        "allow": ["keep"],
        "deny": [
            "read_file(relative)", "read_file(/absolute)", "read_file(/wild*)",
            "command(rm)", "mcp(example)",
        ],
    }))


def handoff(revision):
    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        raise SystemExit("handoff requires a full commit hash")
    source = subprocess.check_output(["git", "show", f"{revision}:justfile"], cwd=REPO, text=True)
    recipe = re.search(r"^local-claude \*args:\n[ \t]+[^\n]+", source, re.MULTILINE)
    if recipe is None:
        raise SystemExit("local-claude recipe not found")
    print(recipe[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    checks = parser.add_subparsers(dest="check", required=True)
    checks.add_parser("lookup")
    checks.add_parser("handoff").add_argument("revision")
    args = parser.parse_args()
    if args.check == "lookup":
        lookup()
    else:
        handoff(args.revision)


if __name__ == "__main__":
    main()
