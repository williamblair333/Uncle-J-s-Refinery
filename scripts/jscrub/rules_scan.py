#!/usr/bin/env python3
"""rules_scan — check text files against a project's own pattern rules.

jscrub proper only looks for invisible Unicode. This is the pluggable half of
the pre-commit gate: a project keeps its own rules file (what must never be
committed: serial numbers, private addresses, unencrypted secrets...) as data,
and `precommit-scan.sh --rules FILE` runs it over the staged blobs.

Rules file, one rule per line, fields split on whitespace, the regex last so it
may contain spaces. Blank lines and lines starting with # are ignored.

    deny    NAME  REGEX        a line matching REGEX is a hit
    allow   REGEX              a deny match whose text fully matches REGEX is not a hit
    require NAME  GLOB  REGEX  a file whose path matches GLOB must start with REGEX

Regexes are Python `re` syntax; keep them linear (no nested quantifiers), since
`re` has no timeout. Hits print as `path:line:col: NAME`, never the matched
text, so a blocked secret does not land in a terminal log.

Exit: 0 clean, 1 hits, 2 bad rules file or unreadable target (fail closed).
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import sys
from dataclasses import dataclass
from pathlib import Path

EXIT_OK, EXIT_FINDINGS, EXIT_INCOMPLETE = 0, 1, 2


@dataclass(frozen=True)
class Rules:
    deny: list[tuple[str, re.Pattern[str]]]
    allow: list[re.Pattern[str]]
    require: list[tuple[str, str, re.Pattern[str]]]


class RulesError(ValueError):
    pass


def load_rules(path: Path) -> Rules:
    deny, allow, require = [], [], []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        kind = line.split(None, 1)[0]
        want = {"deny": 3, "allow": 2, "require": 4}.get(kind)
        if want is None:
            raise RulesError(f"{path}:{n}: unknown rule kind {kind!r}")
        parts = line.split(None, want - 1)
        if len(parts) != want:
            raise RulesError(f"{path}:{n}: {kind} needs {want - 1} fields")
        try:
            rx = re.compile(parts[-1])
        except re.error as e:
            raise RulesError(f"{path}:{n}: bad regex: {e}") from e
        if kind == "deny":
            deny.append((parts[1], rx))
        elif kind == "allow":
            allow.append(rx)
        else:
            require.append((parts[1], parts[2], rx))
    if not (deny or require):
        raise RulesError(f"{path}: no deny or require rules; refusing to report clean")
    return Rules(deny, allow, require)


def scan_text(rel: str, text: str, rules: Rules) -> list[str]:
    hits = []
    for name, glob, rx in rules.require:
        if fnmatch.fnmatch(rel, glob) and not rx.match(text):
            hits.append(f"{rel}:1:1: {name}")
    for ln, line in enumerate(text.splitlines(), 1):
        for name, rx in rules.deny:
            for m in rx.finditer(line):
                if any(a.fullmatch(m.group(0)) for a in rules.allow):
                    continue
                hits.append(f"{rel}:{ln}:{m.start() + 1}: {name}")
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check text files against a project's pattern rules.")
    ap.add_argument("--rules", required=True, type=Path)
    ap.add_argument("files", nargs="*", type=Path,
                    help="relative paths are reported as given (no leading ./)")
    a = ap.parse_args(argv)
    try:
        rules = load_rules(a.rules)
    except (OSError, RulesError) as e:
        print(f"rules_scan: {e}", file=sys.stderr)
        return EXIT_INCOMPLETE
    rc = EXIT_OK
    for f in a.files:
        rel = f.as_posix().removeprefix("./")
        try:
            text = f.read_bytes().decode("utf-8", errors="replace")
        except OSError as e:
            print(f"rules_scan: cannot read {rel}: {e.strerror}", file=sys.stderr)
            rc = EXIT_INCOMPLETE
            continue
        hits = scan_text(rel, text, rules)
        for h in hits:
            print(h)
        if hits and rc == EXIT_OK:
            rc = EXIT_FINDINGS
    return rc


if __name__ == "__main__":
    sys.exit(main())
