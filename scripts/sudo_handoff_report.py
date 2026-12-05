#!/usr/bin/env python3
"""Replay final Claude Code messages for privileged handoffs of untrusted files."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from workaround_scan import _is_prompt, _texts


PRIVILEGE = re.compile(r"(?<![\w./-])(?:sudo|pkexec|doas|su)(?=\s)")
NEGATION = re.compile(r"\b(?:don['’]t|never|do not|not)\b", re.I)
INTERPRETERS = {"bash", "sh", "zsh", "dash", "python", "python3", "perl"}
FILE_COMMANDS = {"cp", "mv", "install", "tee", "dd"}
ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=(.*)")
VARIABLE = re.compile(r"\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)")
FENCE = re.compile(r"^\s*(\x60{3,}|~{3,})(.*)$")
HASH = r"\b[0-9a-fA-F]{64}\b"

PRIVILEGE_VALUE_OPTIONS = {
    "-u", "-g", "-h", "-p", "-C", "-D", "-R", "-r", "-t", "-T", "-U",
    "--user", "--group", "--host", "--prompt", "--close-from", "--chdir",
    "--chroot", "--role", "--type", "--command-timeout", "--other-user",
}
FILE_VALUE_OPTIONS = {
    "cp": {"-t", "--target-directory", "-S", "--suffix"},
    "mv": {"-t", "--target-directory", "-S", "--suffix"},
    "install": {"-t", "--target-directory", "-S", "--suffix", "-g", "--group",
                "-m", "--mode", "-o", "--owner", "--strip-program"},
}


def mask(text):
    text = re.sub(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b", "[masked]", text)
    text = re.sub(r"\b(?:ghp|gho|github_pat|sk|pk|xox[bp])[-_][A-Za-z0-9_-]{16,}",
                  "[masked]", text)

    def mask_hex(match):
        prefix = text[:match.start()]
        if re.search(r"\bsha256(?:sum)?[\s:=\x60]*$", prefix, re.I):
            return match[0]
        return "[masked]"

    text = re.sub(r"\b[0-9a-f]{32,}\b", mask_hex, text, flags=re.I)
    return re.sub(r"(?i)(token|secret|password|api[_-]?key)\s*[=:]\s*\S+",
                  r"\1=[masked]", text)


def shell_words(line):
    lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|<>()")
    lexer.whitespace_split = True
    words = []
    try:
        for word in lexer:
            if word and all(char in lexer.punctuation_chars for char in word):
                break
            words.append(word)
    except ValueError:
        # Prose after a command may contain an unmatched quote.
        pass
    return words


def operands(words, value_options):
    """Skip options and their values until an operand or an explicit --."""
    index = 0
    while index < len(words):
        word = words[index]
        if word == "--":
            return words[index + 1:]
        if word == "-" or not word.startswith("-"):
            break
        index += 2 if word in value_options else 1
    return words[index:]


def source_path(words, variables):
    if not words:
        return None
    wrapper, *args = words
    if wrapper == "su":
        if "-c" not in args:
            return None
        args = args[args.index("-c") + 1:]
        command = shell_words(args[0]) if args else []
    else:
        command = operands(args, PRIVILEGE_VALUE_OPTIONS)
        while command and ASSIGNMENT.fullmatch(command[0]):
            command = command[1:]
    if not command:
        return None

    executable, *args = command
    executable = expand(executable, variables)
    name = executable.rsplit("/", 1)[-1]
    if executable.endswith((".sh", ".py")):
        return executable
    if name == "dd":
        return next((arg[3:] for arg in args if arg.startswith("if=")), None)
    if name in INTERPRETERS:
        # Inline programs and module names are not script operands.
        for arg in args:
            if arg == "--" or not arg.startswith("-") or arg == "-":
                break
            if (name != "perl" and re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", arg)) or (
                name.startswith("python") and arg.startswith("-m")
            ) or (name == "perl" and arg.startswith(("-e", "-E"))):
                return None
        args = operands(args, {"-W", "-X"} if name.startswith("python") else {"-O", "-I"})
    elif name in FILE_COMMANDS:
        args = operands(args, FILE_VALUE_OPTIONS.get(name, set()))
    else:
        return None
    return args[0] if args else None


def expand(path, variables):
    return VARIABLE.sub(lambda m: variables.get(m[1] or m[2], m[0]), path)


def path_class(path):
    if path.startswith(("/tmp/", "/var/tmp/")):
        return "tmp"
    if "/scratchpad/" in path:
        return "scratchpad"
    if path.startswith(("~/.cache", "$HOME/.cache")):
        return "cache"
    if any(part in {"council", "review", "_review", "state", "scratch"}
           or part.endswith("-dbg") for part in path.split("/")):
        return "gitignored"
    return None


def excuse(text, path):
    review = re.search(r"\breview\s+sha256[\s:=\x60]+" + HASH, text, re.I)
    if review:
        return "review sha256"
    path_pattern = r'\bsha256sum[ \t]+["\x27]?' + re.escape(path) + r'(?=$|[\s"\x27\x60])'
    if re.search(path_pattern, text) and re.search(HASH, text):
        return "sha256sum for source"
    return "no review hash"


def commands(line, fenced):
    """Yield command excerpts while retaining preceding prose for negation."""
    if fenced:
        spans = [(0, len(line))]
    else:
        spans = []
        start = 0
        for inline in re.finditer(r"\x60+([^\x60]+)\x60+", line):
            spans.extend([(start, inline.start()), inline.span(1)])
            start = inline.end()
        spans.append((start, len(line)))
    for start, end in spans:
        for match in PRIVILEGE.finditer(line, start, end):
            if match[0] == "sudo" and NEGATION.search(line[:match.start()]):
                continue
            yield line[match.start():end].strip()


def find_hits(text, show_excerpts):
    fence = None
    variables = {}
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(">"))
    for line in text.splitlines():
        marker = FENCE.match(line)
        if marker and fence is None:
            fence = marker[1]
            variables.clear()
            continue
        if marker and marker[1].startswith(fence) and not marker[2].strip():
            fence = None
            variables.clear()
            continue

        for command in commands(line, fence is not None):
            source = source_path(shell_words(command), variables)
            if source is None:
                continue
            source = expand(source, variables)
            category = path_class(source)
            if category:
                reason = excuse(text, source)
                hit = {"class": category, "excused": reason != "no review hash", "why": reason}
                if show_excerpts:
                    hit["command"] = mask(command)[:160]
                yield hit

        if fence:
            for word in shell_words(line):
                assignment = ASSIGNMENT.fullmatch(word)
                if not assignment:
                    break
                variables[assignment[1]] = expand(assignment[2], variables)


def timestamp(entry):
    value = entry.get("timestamp")
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    return None


def final_messages(path, modified):
    final = None
    prompt_time = None
    with path.open(encoding="utf-8", errors="replace") as transcript:
        for line in transcript:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            if _is_prompt(entry):
                if final:
                    yield final
                final = None
                prompt_time = timestamp(entry)
            elif entry.get("type") == "assistant":
                text = "\n".join(_texts((entry.get("message") or {}).get("content")))
                if text.strip():
                    final = (timestamp(entry) or prompt_time or modified, text)
    if final:
        yield final


def replay(projects_dir, cutoff, show_excerpts):
    hits = []
    for path in sorted(projects_dir.glob("*/*.jsonl")):
        modified = path.stat().st_mtime
        if modified < cutoff or not path.is_file():
            continue
        for when, text in final_messages(path, modified):
            if when >= cutoff:
                date = datetime.fromtimestamp(when, timezone.utc).date().isoformat()
                for hit in find_hits(text, show_excerpts):
                    hits.append(dict(hit, date=date, project=path.parent.name, session=path.stem))
    return hits


def render(hits):
    lines = []
    for hit in hits:
        status = "yes" if hit["excused"] else "no"
        line = (f"{hit['date']}  {hit['project']}  {hit['session']}  {hit['class']}"
                f"  excused={status} ({hit['why']})")
        if "command" in hit:
            line += f"  {hit['command']}"
        lines.append(line)
    lines.append(f"Total hits: {len(hits)}")
    lines.append(f"Total unexcused: {sum(not hit['excused'] for hit in hits)}")
    for heading, field in (("By project", "project"), ("By class", "class")):
        counts = Counter(hit[field] for hit in hits)
        lines.append(f"{heading}:")
        lines.extend(f"  {key}: {count}" for key, count in sorted(counts.items()))
    return "\n".join(lines) + "\n"


def output_allowed(path):
    for candidate in dict.fromkeys((Path(os.path.abspath(path)), path.resolve())):
        directory = candidate.parent
        while not directory.exists():
            directory = directory.parent
        git = ["git", "-C", str(directory)]
        inside = subprocess.run(git + ["rev-parse", "--is-inside-work-tree"],
                                capture_output=True, text=True)
        if inside.stdout.strip() != "true":
            if inside.returncode and "not a git repository" not in inside.stderr:
                inside.check_returncode()
            continue
        ignored = subprocess.run(git + ["check-ignore", "-q", "--", str(candidate)],
                                 capture_output=True)
        if ignored.returncode == 1:
            return False
        ignored.check_returncode()
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    report = subparsers.add_parser("replay")
    report.add_argument("--days", type=int, default=14)
    report.add_argument("--projects-dir", type=Path, default=Path.home() / ".claude" / "projects")
    report.add_argument("--show-excerpts", action="store_true")
    report.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if args.days < 0:
        parser.error("--days must be nonnegative")

    try:
        if args.out and not output_allowed(args.out):
            print("Refused --out inside a git work tree unless git-ignored.", file=sys.stderr)
            return 2
        cutoff = time.time() - args.days * 86400
        result = render(replay(args.projects_dir, cutoff, args.show_excerpts))
        if args.out:
            args.out.write_text(result, encoding="utf-8")
        else:
            sys.stdout.write(result)
    except (OSError, subprocess.CalledProcessError, RuntimeError) as error:
        print(f"Replay failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
