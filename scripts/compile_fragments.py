#!/usr/bin/env python3
"""Compile pending changelog and handoff fragments from the checkout root."""

import argparse
import hashlib
import os
import re
import sys
import tempfile
from pathlib import Path
from stat import S_IMODE

from doc_fragments import FRAGMENT_DIRECTORIES, fragment_text, valid_fragment_name

ENTRY_START = re.compile(r"^(?:## |<!-- fragment: .* -->$)")
FENCE_LINE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def collect_fragments(folder):
    fragments = {}
    for path in sorted(Path(folder).glob("*.md"), reverse=True):
        if not valid_fragment_name(path.name):
            print(f"Warning: ignoring fragment with invalid filename {str(path)!r}", file=sys.stderr)
            continue
        text = fragment_text(Path("."), path)
        if text is not None:
            fragments[path] = text
    return fragments


def scan_document(document):
    markers = set()
    insertion = None
    fence = None
    offset = 0
    for raw_line in document.split("\n"):
        line = raw_line.removesuffix("\r")
        match = FENCE_LINE.match(line)
        if fence is not None:
            if match:
                run, rest = match.groups()
                if run[0] == fence[0] and len(run) >= len(fence) and not rest.strip(" \t"):
                    fence = None
        elif match and (match[1][0] == "~" or "`" not in match[2]):
            fence = match[1]
            fence_start = offset
        elif ENTRY_START.match(line):
            if insertion is None:
                insertion = offset
            if line.startswith("<!-- fragment: "):
                markers.add(line)
        offset += len(raw_line) + 1
    if insertion is None and fence is not None:
        insertion = fence_start
    return markers, insertion


def insert_entries(document, entries, newline, insertion):
    if insertion is not None:
        return document[:insertion] + entries + newline * 2 + document[insertion:]

    if document.strip() and not document.endswith("\n\n") and not document.endswith("\r\n\r\n"):
        document += newline if document.endswith("\n") else newline * 2
    return document + entries + newline


def replace_document(doc, text):
    mode = S_IMODE(doc.stat().st_mode)
    temp = tempfile.NamedTemporaryFile(dir=doc.parent, delete=False)
    temp_path = Path(temp.name)
    try:
        with temp:
            temp.write(text.encode("utf-8"))
        temp_path.chmod(mode)
        os.replace(temp_path, doc)
    finally:
        temp_path.unlink(missing_ok=True)


def compile_document(doc, fragments):
    document = doc.read_bytes().decode("utf-8")
    first_line_end = document.find("\n")
    newline = "\r\n" if first_line_end > 0 and document[first_line_end - 1] == "\r" else "\n"

    markers, insertion = scan_document(document)
    seen = set()
    duplicates = set()
    entries = []
    for path, text in fragments.items():
        entry = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        digest = hashlib.sha256(entry.encode("utf-8")).hexdigest()[:12]
        marker = f"<!-- fragment: {path.name} sha256:{digest} -->"
        normalized = entry.rstrip()
        if marker in markers:
            seen.add(normalized)
            continue
        if normalized in seen:
            duplicates.add(path)
        else:
            entries.append(marker + newline + entry.replace("\n", newline))
        seen.add(normalized)
    if entries:
        replace_document(doc, insert_entries(document, (newline * 2).join(entries), newline, insertion))
    # Keep the marked fragment available for retry until its duplicates are gone.
    for path in sorted(fragments, key=lambda path: path not in duplicates):
        path.unlink()
        if path in duplicates:
            print(f"Dropped duplicate fragment: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="exit 1 if any fragment is pending")
    parser.add_argument("--dry-run", action="store_true", help="report planned changes without writing")
    args = parser.parse_args()

    pending = {Path(doc): collect_fragments(folder) for doc, folder in FRAGMENT_DIRECTORIES.items()}
    for doc, fragments in pending.items():
        if not fragments:
            continue
        names = ", ".join(str(path) for path in fragments)
        if args.check:
            print(f"Pending for {doc}: {names}")
            continue
        if args.dry_run:
            print(f"Would compile into {doc} and remove: {names}")
            continue

        compile_document(doc, fragments)

    return int(args.check and any(pending.values()))


if __name__ == "__main__":
    raise SystemExit(main())
