#!/usr/bin/env python3
"""Configure fail-closed Claude Code guards without reformatting settings."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import tempfile


GUARDS = (
    "surface-write-guard", "pretool-guard", "token-guard", "credential-guard",
    "edit-surface-guard", "session-edit-guard", "push-guard", "delete-guard",
    "publish-guard", "preflight-gate", "dcup_guard",
)
GUARD_SCRIPT = re.compile(
    r"(?<![\w.-])(" + "|".join(GUARDS) + r")(?:\.(?:sh|py))?(?![\w./-])"
)
# The supported shell words are the default double-quoted $HOME path and the
# absolute paths emitted by shlex.quote (including concatenated quoted pieces).
WRAPPER = re.compile(
    r"""^\[ -e ("\$HOME/\.config/uj-guards/disabled/[^"]+"|"""
    r"""(?:[\w@%+=:,./-]+|'[^']*'|"'")+) \] && exit 0; """
)
DECODER = json.JSONDecoder()
MISSING = object()


def skip_space(source, position):
    while position < len(source) and source[position] in " \t\r\n":
        position += 1
    return position


def members(source, start):
    """Map object keys to key start, value start and value end offsets."""
    if start is None or source[start] != "{":
        return {}
    result = {}
    position = skip_space(source, start + 1)
    while source[position] != "}":
        key, key_end = DECODER.raw_decode(source, position)
        value_start = skip_space(source, skip_space(source, key_end) + 1)
        _, value_end = DECODER.raw_decode(source, value_start)
        result[key] = (position, value_start, value_end)
        position = skip_space(source, value_end)
        if source[position] == ",":
            position = skip_space(source, position + 1)
    return result


def elements(source, start):
    if start is None or source[start] != "[":
        return
    position = skip_space(source, start + 1)
    while source[position] != "]":
        yield position
        _, end = DECODER.raw_decode(source, position)
        position = skip_space(source, end)
        if source[position] == ",":
            position = skip_space(source, position + 1)


def value(source, span, default=None):
    return default if span is None else DECODER.raw_decode(source, span[1])[0]


def value_start(fields, key):
    span = fields.get(key)
    return span[1] if span else None


def guard_entries(source):
    root = members(source, skip_space(source, 0))
    hooks = members(source, value_start(root, "hooks"))
    occurrences = defaultdict(int)
    for index, group_start in enumerate(elements(source, value_start(hooks, "PreToolUse"))):
        group = members(source, group_start)
        matcher = value(source, group.get("matcher"))
        for ordinal, start in enumerate(elements(source, value_start(group, "hooks"))):
            fields = members(source, start)
            command_span = fields.get("command")
            command = value(source, command_span)
            if not isinstance(command, str) or value(source, fields.get("type"), "command") != "command":
                continue
            wrapper = WRAPPER.match(command)
            bare = command
            if wrapper:
                switch = shlex.split(wrapper[1])[0]
                tail = command[wrapper.end():]
                guard = GUARD_SCRIPT.search(tail)
                if guard and switch.rsplit("/", 1)[-1] == guard[1]:
                    bare = tail
                else:
                    wrapper = None
            match = GUARD_SCRIPT.search(bare)
            if not match:
                continue
            name = match[1]
            identity = (json.dumps(matcher), bare)
            occurrences[identity] += 1
            yield (*identity, occurrences[identity]), (index, ordinal, name, fields, command, wrapper)


def prefix(name, switch_dir):
    if switch_dir is None:
        path = f'"$HOME/.config/uj-guards/disabled/{name}"'
    else:
        path = shlex.quote(str(switch_dir.expanduser().absolute() / name))
    return f"[ -e {path} ] && exit 0; "


def field_insertion(source, fields):
    spans = list(fields.values())
    first_key = spans[0][0]
    start, _, end = spans[-1]
    line_start = source.rfind("\n", 0, start) + 1
    indent = source[line_start:start]
    if line_start and not indent.strip(" \t"):
        newline = "\r\n" if source[line_start - 2:line_start] == "\r\n" else "\n"
        separator = newline + indent
    elif len(spans) > 1:
        separator = source[spans[-2][2]:start].partition(",")[2]
    else:
        separator = " "
    _, first_value, _ = spans[0]
    _, key_end = DECODER.raw_decode(source, first_key)
    return end, f',{separator}"onFailure"{source[key_end:first_value]}"block"'


def apply_or_check(source, switch_dir, check):
    edits = []
    present = set()
    gaps = False
    for _, (group, hook, name, fields, command, wrapper) in guard_entries(source):
        present.add(name)
        expected = prefix(name, switch_dir)
        failure = fields.get("onFailure")
        missing = []
        if not command.startswith(expected):
            missing.append("off-switch wrapper")
            start, end = fields["command"][1:]
            if wrapper:
                edits.append((start, end, json.dumps(expected + command[wrapper.end():])))
            else:
                # Insert inside the string to preserve the original JSON escapes.
                edits.append((start + 1, start + 1, json.dumps(expected)[1:-1]))
        if value(source, failure) != "block":
            missing.append('onFailure="block"')
            if failure is None:
                end, insertion = field_insertion(source, fields)
                edits.append((end, end, insertion))
            else:
                edits.append((*failure[1:], '"block"'))
        if check and missing:
            gaps = True
            print(f"PreToolUse[{group}].hooks[{hook}] {name}: missing {', '.join(missing)}")
    if check:
        absent = [name for name in GUARDS if name not in present]
        if absent:
            print("Absent guards: " + ", ".join(absent))
    return edits, int(gaps)


def remove_field(fields, key):
    spans = list(fields.values())
    field = fields[key]
    index = spans.index(field)
    if index:
        return spans[index - 1][2], field[2], ""
    return field[0], spans[1][0], ""


def undo(source, previous):
    edits = []
    originals = dict(guard_entries(previous))
    for identity, (_, _, _, fields, command, wrapper) in guard_entries(source):
        old = originals.get(identity)
        if old is None or wrapper is None:
            continue
        _, _, _, old_fields, old_command, old_wrapper = old
        if command != old_command:
            start, end = fields["command"][1:]
            encoded_prefix = json.dumps(wrapper[0])[1:-1]
            if old_wrapper is None and source.startswith(encoded_prefix, start + 1):
                edits.append((start + 1, start + 1 + len(encoded_prefix), ""))
            else:
                old_start, old_end = old_fields["command"][1:]
                edits.append((start, end, previous[old_start:old_end]))
        failure = fields.get("onFailure")
        old_failure = old_fields.get("onFailure")
        if value(source, failure) == "block" and value(previous, old_failure, MISSING) != "block":
            if old_failure is None:
                edits.append(remove_field(fields, "onFailure"))
            else:
                edits.append((*failure[1:], previous[old_failure[1]:old_failure[2]]))
    return patched(source, edits)


def patched(source, edits):
    for start, end, replacement in sorted(edits, reverse=True):
        source = source[:start] + replacement + source[end:]
    return source


def atomic_write(path, contents, mode):
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(contents.encode("utf-8"))
            os.chmod(temporary, mode)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def reject_constant(constant):
    raise ValueError(f"invalid JSON constant {constant}")


def read_settings(path):
    source = path.read_bytes().decode("utf-8")
    if not isinstance(json.loads(source, parse_constant=reject_constant), dict):
        raise ValueError("settings must be a JSON object")
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, default=Path.home() / ".claude/settings.json")
    parser.add_argument("--switch-dir", type=Path, help="default: $HOME/.config/uj-guards/disabled")
    actions = parser.add_mutually_exclusive_group(required=True)
    for action in ("apply", "check", "undo"):
        actions.add_argument(f"--{action}", action="store_true")
    args = parser.parse_args()
    try:
        settings = args.settings.expanduser()
        path = settings.resolve()
        source = read_settings(path)
        backup_prefix = settings.name + ".bak-fail-closed-"
        if args.undo:
            result = source
            backups = sorted(
                (p for p in settings.parent.iterdir() if p.name.startswith(backup_prefix)),
                reverse=True,
            )
            # Replay snapshots newest first to preserve fields that the
            # operator had already configured before our first change.
            for backup in backups:
                result = undo(result, read_settings(backup))
        else:
            edits, status = apply_or_check(source, args.switch_dir, args.check)
            if args.check:
                return status
            result = patched(source, edits)
        if result != source:
            mode = stat.S_IMODE(path.stat().st_mode)
            if args.apply:
                timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
                atomic_write(settings.with_name(backup_prefix + timestamp), source, mode)
            atomic_write(path, result, mode)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"hooks_fail_closed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
