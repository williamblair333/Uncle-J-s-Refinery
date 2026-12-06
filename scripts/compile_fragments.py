#!/usr/bin/env python3
"""Compile pending changelog and handoff fragments from the checkout root."""

import argparse
import re
from pathlib import Path

DOCUMENTS = ("CHANGELOG.md", "HANDOFF.md")


def collect_fragments(doc):
    folder = Path(f"{doc.stem.lower()}.d")
    return sorted(
        (path for path in folder.glob("*.md") if path.is_file() and path.name != "README.md"),
        reverse=True,
    )


def insert_entries(document, entries):
    heading = re.search(r"^## ", document, re.MULTILINE)
    if heading:
        return document[:heading.start()] + entries + "\n\n" + document[heading.start():]

    if document.strip() and not document.endswith("\n\n"):
        document += "\n" if document.endswith("\n") else "\n\n"
    return document + entries + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="exit 1 if any fragment is pending")
    parser.add_argument("--dry-run", action="store_true", help="report planned changes without writing")
    args = parser.parse_args()

    pending = {doc: collect_fragments(doc) for doc in map(Path, DOCUMENTS)}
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

        entries = [path.read_text(encoding="utf-8").strip("\n") for path in fragments]
        combined = "\n\n".join(entry for entry in entries if entry.strip())
        if combined:
            document = doc.read_text(encoding="utf-8")
            doc.write_text(insert_entries(document, combined), encoding="utf-8")
        for path in fragments:
            path.unlink()

    return int(args.check and any(pending.values()))


if __name__ == "__main__":
    raise SystemExit(main())
