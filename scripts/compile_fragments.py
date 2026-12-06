#!/usr/bin/env python3
"""Compile pending changelog and handoff fragments from the checkout root."""

import argparse
import os
import re
import tempfile
from pathlib import Path
from stat import S_IMODE

from doc_fragments import FRAGMENT_DIRECTORIES, fragment_text

ENTRY_START = re.compile(r"^(?:## |<!-- fragment: .* -->\r?$)", re.MULTILINE)


def collect_fragments(folder):
    fragments = {}
    for path in sorted(Path(folder).glob("*.md"), reverse=True):
        text = fragment_text(Path("."), path)
        if text is not None:
            fragments[path] = text
    return fragments


def insert_entries(document, entries, newline):
    heading = ENTRY_START.search(document)
    if heading:
        return document[:heading.start()] + entries + newline * 2 + document[heading.start():]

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

    document_lines = set(document.replace("\r\n", "\n").split("\n"))
    seen = set()
    duplicates = set()
    entries = []
    for path, text in fragments.items():
        marker = f"<!-- fragment: {path.name} -->"
        entry = text.replace("\r\n", "\n").strip("\n")
        normalized = entry.rstrip()
        if marker in document_lines:
            seen.add(normalized)
            continue
        if normalized in seen:
            duplicates.add(path)
        else:
            entries.append(marker + newline + entry.replace("\n", newline))
        seen.add(normalized)
    if entries:
        replace_document(doc, insert_entries(document, (newline * 2).join(entries), newline))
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
