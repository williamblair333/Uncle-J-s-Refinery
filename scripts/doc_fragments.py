"""Shared fragment checks for the session-end documentation guards."""

import os
import subprocess
from pathlib import Path

FRAGMENT_HINT = "Add a fragment (changelog.d/<date>-<topic>.md, handoff.d/<date>-<topic>.md) or stage the doc."


def docs_with_fragments(root, docs, *, staged, exclude_prefixes=()):
    """Return the mandatory docs with a nonblank added or modified fragment."""
    by_directory = {f"{Path(doc).stem.lower()}.d": doc for doc in docs}
    revision = "--cached" if staged else "HEAD"
    diff = subprocess.run(
        ["git", "-C", root, "diff", revision, "--no-renames", "--diff-filter=AM", "--name-only", "-z", "--"],
        capture_output=True, timeout=10,
    )
    satisfied = set()
    if diff.returncode:
        return satisfied

    for name in diff.stdout.split(b"\0"):
        path = os.fsdecode(name)
        folder, _, filename = path.partition("/")
        doc = by_directory.get(folder)
        if (doc is None or doc in satisfied or "/" in filename
                or not filename.endswith(".md") or path.startswith(exclude_prefixes)):
            continue
        if staged:
            blob = subprocess.run(
                ["git", "-C", root, "cat-file", "blob", f":{path}"],
                capture_output=True, timeout=10,
            )
            if blob.returncode:
                continue
            content = blob.stdout
        else:
            try:
                content = Path(root, path).read_bytes()
            except OSError:
                continue
        if content.decode("utf-8", errors="replace").strip():
            satisfied.add(doc)
    return satisfied
