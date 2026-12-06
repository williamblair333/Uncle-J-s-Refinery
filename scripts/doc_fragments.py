"""Validate fragments for the documentation guards and compiler."""

import os
import subprocess
from pathlib import Path

FRAGMENT_DIRECTORIES = {"CHANGELOG.md": "changelog.d", "HANDOFF.md": "handoff.d"}
FRAGMENT_HINT = "Add a fragment (changelog.d/<date>-<topic>.md, handoff.d/<date>-<topic>.md) or stage the doc."


def valid_fragment_name(name):
    return "-->" not in name and all(ord(char) >= 0x20 and char != "\x7f" for char in name)


def fragment_text(root, path, *, staged_entry=None):
    """Return valid fragment text, or None if this path cannot supply an entry."""
    if (
        len(path.parts) != 2
        or path.parts[0] not in FRAGMENT_DIRECTORIES.values()
        or not path.name.endswith(".md")
        or path.name.lower().startswith("readme")
        or not valid_fragment_name(path.name)
    ):
        return None

    if staged_entry is not None:
        mode, oid = staged_entry
        if mode not in {b"100644", b"100755"}:
            return None
        blob = subprocess.run(
            ["git", "-C", root, "cat-file", "blob", oid],
            capture_output=True, timeout=10,
        )
        if blob.returncode:
            return None
        content = blob.stdout
    else:
        file = Path(root) / path
        if file.is_symlink() or file.parent.is_symlink() or not file.is_file():
            return None
        try:
            content = file.read_bytes()
        except OSError:
            return None

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return text if text.strip() else None


def docs_with_fragments(root, docs, *, staged, exclude_prefixes=()):
    """Return the mandatory docs with a valid added or modified fragment."""
    by_directory = {folder: doc for doc, folder in FRAGMENT_DIRECTORIES.items() if doc in docs}
    if not by_directory:
        return set()

    revision = "--cached" if staged else "HEAD"
    diff = subprocess.run(
        ["git", "-C", root, "diff", revision, "--no-renames", "--diff-filter=AMT",
         "--raw", "--no-abbrev", "-z", "--", *by_directory],
        capture_output=True, timeout=10,
    )
    satisfied = set()
    if diff.returncode or not diff.stdout:
        return satisfied

    head_blobs = set()
    head = subprocess.run(
        ["git", "-C", root, "rev-parse", "--verify", "--quiet", "HEAD"],
        capture_output=True, timeout=10,
    )
    if head.returncode == 0:
        tree = subprocess.run(
            ["git", "-C", root, "ls-tree", "-r", "-z", "--full-tree", head.stdout.strip()],
            capture_output=True, timeout=10,
        )
        if tree.returncode:
            return satisfied
        for record in tree.stdout.split(b"\0")[:-1]:
            _, kind, oid = record.split(b"\t", 1)[0].split()
            if kind == b"blob":
                head_blobs.add(oid)
    elif head.returncode != 1:
        return satisfied

    records = iter(diff.stdout.split(b"\0")[:-1])
    for metadata, name in zip(records, records):
        filename = os.fsdecode(name)
        if filename.startswith(exclude_prefixes):
            continue
        path = Path(filename)
        doc = by_directory.get(path.parts[0])
        if doc is None or doc in satisfied:
            continue
        _, mode, _, oid, _ = metadata.split()
        if fragment_text(root, path, staged_entry=(mode, oid) if staged else None) is None:
            continue
        if not staged:
            blob = subprocess.run(
                ["git", "-C", root, "hash-object", "--", filename],
                capture_output=True, timeout=10,
            )
            if blob.returncode:
                continue
            oid = blob.stdout.strip()
        if oid not in head_blobs:
            satisfied.add(doc)
    return satisfied
