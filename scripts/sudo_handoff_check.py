#!/usr/bin/env python3
"""Stop once when a privileged handoff lacks a verified source hash."""

from concurrent.futures import Future
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from threading import Thread
import time

from sudo_handoff_report import (
    ASSIGNMENT, FENCE, HASH, commands, excuse, expand, path_class, shell_words, source_path,
)
from workaround_scan import _tail_lines, _texts

MAX_BYTES = 10_000_000
HASH_TIMEOUT = 2


def _last_assistant(path):
    for line in reversed(_tail_lines(Path(path))):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict) and entry.get("type") == "assistant":
            return "\n".join(_texts((entry.get("message") or {}).get("content")))
    return ""


def _untrusted_sources(text):
    fence = None
    variables = {}
    for line in text.splitlines():
        if line.lstrip().startswith(">"):
            continue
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
            if source is not None:
                source = expand(source, variables)
                if path_class(source):
                    yield source

        if fence:
            for word in shell_words(line):
                assignment = ASSIGNMENT.fullmatch(word)
                if not assignment:
                    break
                variables[assignment[1]] = expand(assignment[2], variables)


def _claimed_hashes(text, path):
    if excuse(text, path) == "no review hash":
        return set()
    review = r"\breview\s+sha256[\s:=\x60]+"
    checksum = (r"""\bsha256sum[ \t]+["']?""" + re.escape(path)
                + r"""["']?[\s\x60]+""")
    return {
        match[1].lower()
        for prefix, flags in ((review, re.I), (checksum, 0))
        for match in re.finditer(prefix + "(" + HASH + ")", text, flags)
    }


def _read_hash(path):
    before = os.stat(path)
    if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
        return None
    # Nonblocking open also covers replacement with a pipe after stat.
    with open(
        path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)
    ) as file:
        opened = os.fstat(file.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
            return None
        if opened.st_size > MAX_BYTES:
            return None
        data = file.read(MAX_BYTES + 1)
        after = os.stat(path)
        if len(data) != opened.st_size or not os.path.samestat(opened, after):
            return None
        if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (
            after.st_size, after.st_mtime_ns, after.st_ctime_ns
        ):
            return None
    return hashlib.sha256(data).hexdigest()


def _current_hash(path):
    # A daemon lets the hook return even if the filesystem stalls in a read.
    result = Future()

    def read():
        try:
            result.set_result(_read_hash(path))
        except Exception as error:
            result.set_exception(error)

    Thread(target=read, daemon=True).start()
    try:
        return result.result(timeout=HASH_TIMEOUT)
    except (OSError, TimeoutError):
        return None


def _log(hook, reasons):
    path = Path(os.environ.get("SUDO_HANDOFF_LOG")
                or Path.home() / ".claude" / "state" / "sudo-handoff.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as log:
        log.write(json.dumps({
            "ts": round(time.time(), 1),
            "cwd": hook.get("cwd"),
            "paths": len(reasons),
            "reasons": reasons,
        }) + "\n")


def decide(hook: dict) -> dict | None:
    try:
        if hook.get("stop_hook_active") or os.environ.get("SUDO_HANDOFF_CHECK") == "off":
            return None
        if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
            return None
        text = hook.get("last_assistant_message") or ""
        if not text and hook.get("transcript_path"):
            text = _last_assistant(hook["transcript_path"])

        lines = []
        reasons = []
        for source in dict.fromkeys(_untrusted_sources(text)):
            claimed = _claimed_hashes(text, source)
            path = Path(source).expanduser()
            if source.startswith("$HOME/"):
                path = Path.home() / source[len("$HOME/"):]
            if not path.is_absolute():
                path = Path(hook.get("cwd") or ".") / path
            digest = _current_hash(path)
            if digest is None:
                reason = "unverifiable"
            elif digest in claimed:
                continue
            else:
                reason = "hash mismatch" if claimed else "no hash"
            reasons.append(reason)
            lines.append(f"  - {source} ({reason})")
            if digest is not None:
                lines.append(f"    review sha256 {digest}")

        if not reasons:
            return None
        _log(hook, reasons)
        return {"decision": "block", "reason": "\n".join([
            "Privileged handoff requires a verified source hash. Add the indicated line for each file:",
            *lines,
            "Get the script reviewed (pre-mortem or the manager) before handing it over, "
            "because a hash only proves which file it is.",
        ])}
    except Exception:
        return None


def main() -> int:
    try:
        verdict = decide(json.load(sys.stdin))
        if verdict:
            print(json.dumps(verdict))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
