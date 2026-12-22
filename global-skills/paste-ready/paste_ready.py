#!/usr/bin/env python3
"""Turn a draft into clean plain-text files, one per field, ready to paste elsewhere.

Copying out of a terminal picks up hard line breaks, indents and markdown marks. This
writes each field to its own file and prints the command that copies it. It never touches
the clipboard and never sends anything.

  paste_ready.py NAME < draft.txt

A draft that opens with "Subject: ..." (or "Title: ...") gives NAME-subject.txt and
NAME-body.txt. For other fields put "=== field name" on a line of its own before each one.

Files go to ~/paste, or $PASTE_READY_DIR. They are readable by you only.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import sys
import textwrap
import unicodedata
from pathlib import Path

MIN_WRAP, MAX_WRAP = 50, 100        # a line is "wrapped" only at a width in this range
FIELD = re.compile(r"^===[ \t]+(\S.*)$")
LEAD = re.compile(r"^(subject|title):[ \t]*(.+)$", re.IGNORECASE)
LIST_ITEM = re.compile(r"^\s*(?:[-*+•]|\d{1,3}[.)])\s+")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
STRAIGHT = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"',
    "\u2026": "...", "\u2011": "-",
    "\u00a0": " ", "\u202f": " ", "\u2007": " ", "\u2009": " ", "\t": " ",
    "\u200b": None, "\u2060": None, "\ufeff": None, "\u00ad": None,
})
MARKS = [
    (re.compile(r"^\s{0,3}#{1,6}\s+"), ""),
    (re.compile(r"^\s{0,3}>\s?"), ""),
    (re.compile(r"(?<![\w*])\*\*(?=\S)([^*]+)(?<=\S)\*\*(?![\w*])"), r"\1"),
    (re.compile(r"(?<![\w*])\*(?=\S)([^*]+)(?<=\S)\*(?![\w*])"), r"\1"),
    (re.compile(r"`([^`]+)`"), r"\1"),
    (re.compile(r"\[([^\]\[]+)\]\((https?://[^\s)]+)\)"),
     lambda m: m[1] if m[1] == m[2] else f"{m[1]} ({m[2]})"),
]


def starts_item(line: str, before: list[str]) -> bool:
    """A number opens a list item only as 1, or after another item: in "section 10 or / 13."
    the wrap put it there."""
    if not LIST_ITEM.match(line):
        return False
    number = re.match(r"\s*(\d+)", line)
    return not number or int(number[1]) == 1 or any(LIST_ITEM.match(b) for b in before)


def unwrap(lines: list[str]) -> list[str]:
    """Join a line to the next only where the next word wouldn't have fitted on it, so a
    hard-wrapped paragraph becomes one line but an address or signature keeps its lines."""
    width = max((len(ln) for ln in lines if len(ln) <= MAX_WRAP), default=0)
    out: list[str] = []
    previous = ""
    for line in lines:
        wrapped = (previous and MIN_WRAP <= width and len(previous) <= MAX_WRAP
                   and not starts_item(line, out)
                   and len(previous) + 1 + len(line.split()[0]) > width)
        if wrapped:
            out[-1] += " " + line.strip()
        else:
            out.append(line)
        previous = line
    return out


def clean(text: str, keep_lines: bool = False) -> str:
    text = ANSI.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = unicodedata.normalize("NFC", text).translate(STRAIGHT)
    text = textwrap.dedent("".join(c for c in text if c == "\n" or unicodedata.category(c) != "Cc"))
    paragraphs: list[list[str]] = [[]]
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            continue
        if not line.strip():
            paragraphs.append([])
            continue
        for pattern, plain in MARKS:
            line = pattern.sub(plain, line)
        item = LIST_ITEM.match(line)
        line = re.sub(r"^(\s*)[*+•](\s)", r"\1-\2", line.rstrip()) if item else line.strip()
        if line:
            paragraphs[-1].append(line)
    done = [p if keep_lines else unwrap(p) for p in paragraphs if p]
    return "\n\n".join("\n".join(p) for p in done)


def split_fields(text: str) -> list[tuple[str, str]]:
    """[(field, text)] from "=== name" lines, else a leading Subject/Title line, else body."""
    lines = text.lstrip("\ufeff\n\r ").splitlines()
    if any(FIELD.match(ln) for ln in lines):
        fields: list[tuple[str, list[str]]] = []
        for line in lines:
            if m := FIELD.match(line):
                fields.append((m[1], []))
            elif fields:
                fields[-1][1].append(line)
            elif line.strip():
                raise ValueError('text before the first "=== field" line')
        return [(name, "\n".join(body)) for name, body in fields]
    lead = LEAD.match(lines[0].replace("**", "")) if lines else None
    if lead:
        return [(lead[1], lead[2]), ("body", "\n".join(lines[1:]))]
    return [("body", text)]


def slug(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:60].strip("-")


def write_fields(folder: Path, name: str, fields: list[tuple[str, str]]) -> list[Path]:
    """Write one file per field. A taken name gets a number: an earlier draft stays as it is."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    base, n = name, 1
    while any((folder / f"{base}-{f}.txt").exists() for f, _ in fields):
        n += 1
        base = f"{name}-{n}"
    paths = []
    for field, text in fields:
        path = folder / f"{base}-{field}.txt"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)           # no final newline: some boxes treat it as Enter
        paths.append(path)
    return paths


def copy_command(path: Path) -> str | None:
    quoted = shlex.quote(str(path))
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        return f"wl-copy < {quoted}"
    if shutil.which("xclip"):
        # xclip stays behind to serve the clipboard; holding the terminal's output looks like a hang.
        return f"xclip -selection clipboard < {quoted} > /dev/null 2>&1"
    for tool in ("wl-copy", "pbcopy", "clip.exe"):
        if shutil.which(tool):
            return f"{tool} < {quoted}"
    return None


def open_command(path: Path) -> str | None:
    for tool in ("xdg-open", "open", "notepad.exe"):
        if shutil.which(tool):
            return f"{tool} {shlex.quote(str(path))}"
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", help="short name for the files, e.g. landlord-tap")
    ap.add_argument("--keep-lines", action="store_true", help="don't join wrapped lines (poems, addresses)")
    args = ap.parse_args(argv)
    name = slug(args.name)
    if not name:
        ap.error("the name needs at least one letter or digit")
    try:
        raw = split_fields(sys.stdin.buffer.read().decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        print(f"paste-ready: {exc}", file=sys.stderr)
        return 2
    fields = [(slug(f) or f"field-{i}", clean(t, args.keep_lines)) for i, (f, t) in enumerate(raw, 1)]
    names = [f for f, _ in fields]
    if len(set(names)) != len(names):
        print("paste-ready: two fields have the same name", file=sys.stderr)
        return 2
    empty = [f for f, t in fields if not t]
    if empty:
        print(f"paste-ready: nothing to write for: {', '.join(empty)}", file=sys.stderr)
        return 2
    folder = Path(os.environ.get("PASTE_READY_DIR") or Path.home() / "paste").expanduser().absolute()
    paths = write_fields(folder, name, fields)
    for (field, text), path in zip(fields, paths):
        print(f"{field}: {path}")
        print(f"  copy: {copy_command(path) or 'no copy program found; open the file instead'}")
        special = sorted({c for c in text if ord(c) > 126})
        if special:
            print(f"  kept special characters: {' '.join(special)}")
    opener = open_command(paths[-1])
    if opener:
        print(f"open: {opener}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
