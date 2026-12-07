#!/usr/bin/env python3
"""Configure fail-closed Claude Code guards without reformatting settings."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import tempfile


GUARDS = {
    "surface-write-guard": {"surface-write-guard.sh"},
    "pretool-guard": {"pretool-guard.sh"},
    "token-guard": {"token-guard.sh", "token-guard.py"},
    "credential-guard": {"credential-guard.sh"},
    "edit-surface-guard": {"edit-surface-guard.sh"},
    "session-edit-guard": {"session-edit-guard.sh", "session_edit_guard.py"},
    "push-guard": {"push-guard.sh"},
    "delete-guard": {"delete-guard.sh", "delete_guard.py"},
    "publish-guard": {"publish-guard.sh", "publish_guard.py"},
    "preflight-gate": {"preflight-gate.sh", "preflight_gate.py"},
}
INTERPRETER = re.compile(r"(?:ba|da|z|k)?sh|python(?:[0-9.]+)?|node|perl|ruby")
# Locate shell separators outside quotes and comments. shlex then decodes the
# words in each command without losing the distinction between ";" and ;.
COMMAND_BOUNDARY = re.compile(
    r"""'[^']*'|"(?:\\.|[^"\\])*"|\\[\s\S]|\#[^\n]*|[<>][&|]|&>"""
    r"""|(?P<separator>[;|&()\n]+)"""
)
# The supported shell words are the default double-quoted $HOME path and the
# absolute paths emitted by shlex.quote (including concatenated quoted pieces).
WRAPPER = re.compile(
    r"""^\[ -[ef] ("\$HOME/\.config/uj-guards/disabled/[^"]+"|"""
    r"""(?:[\w@%+=:,./-]+|'[^']*'|"'")+) \] && exit 0; """
)
DECODER = json.JSONDecoder()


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


def hook_entries(source):
    root = members(source, skip_space(source, 0))
    hooks = members(source, value_start(root, "hooks"))
    for group_index, group_start in enumerate(elements(source, value_start(hooks, "PreToolUse"))):
        group = members(source, group_start)
        for hook_index, start in enumerate(elements(source, value_start(group, "hooks"))):
            _, end = DECODER.raw_decode(source, start)
            yield ("PreToolUse", group_index, hook_index), start, end


def display_path(path):
    event, group, hook = path
    return f"{event}[{group}].hooks[{hook}]"


def matching_guards(command):
    names = set()
    start = 0
    ends = [match.span() for match in COMMAND_BOUNDARY.finditer(command) if match["separator"]]
    for end, next_start in [*ends, (len(command), len(command))]:
        words = shlex.split(command[start:end], comments=True)
        start = next_start
        if not words:
            continue
        candidates = [words[0].rsplit("/", 1)[-1]]
        if len(words) > 1 and INTERPRETER.fullmatch(candidates[0]):
            candidates.append(words[1].rsplit("/", 1)[-1])
        names.update(name for name, aliases in GUARDS.items() if aliases.intersection(candidates))
    return names


def prefix(name, switch_dir):
    if switch_dir is None:
        path = f'"$HOME/.config/uj-guards/disabled/{name}"'
    else:
        path = shlex.quote(str(switch_dir / name))
    return f"[ -f {path} ] && exit 0; "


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


def apply_or_check(source, switch_dir, check, expected_counts):
    edits = []
    changes = []
    counts = dict.fromkeys(GUARDS, 0)
    closed = dict.fromkeys(GUARDS, 0)
    unparseable = False
    for path, start, end in hook_entries(source):
        fields = members(source, start)
        command = value(source, fields.get("command"))
        if not isinstance(command, str) or value(source, fields.get("type"), "command") != "command":
            continue
        wrapper = WRAPPER.match(command)
        bare = command[wrapper.end():] if wrapper else command
        try:
            names = matching_guards(bare)
        except ValueError as exc:
            if check:
                unparseable = True
                print(f"{display_path(path)}: unparseable command ({exc})")
            continue
        if len(names) > 1:
            raise ValueError(f"{display_path(path)} names multiple guards: {', '.join(sorted(names))}")
        if not names:
            continue
        name = names.pop()
        counts[name] += 1
        expected = prefix(name, switch_dir)
        failure = fields.get("onFailure")
        missing = []
        entry_edits = []
        if command != expected + bare:
            missing.append("off-switch wrapper")
            command_start, command_end = fields["command"][1:]
            if wrapper:
                entry_edits.append((command_start, command_end, json.dumps(expected + bare)))
            else:
                # Insert inside the string to preserve the original JSON escapes.
                entry_edits.append((command_start + 1, command_start + 1, json.dumps(expected)[1:-1]))
        if value(source, failure) != "block":
            missing.append('onFailure="block"')
            if failure is None:
                offset, insertion = field_insertion(source, fields)
                entry_edits.append((offset, offset, insertion))
            else:
                entry_edits.append((*failure[1:], '"block"'))
        if not missing:
            closed[name] += 1
        elif check:
            print(f"{display_path(path)} {name}: missing {', '.join(missing)}")
        else:
            before = source[start:end]
            after = patched(before, [(a - start, b - start, text) for a, b, text in entry_edits])
            changes.append({
                "path": path, "guard": name, "before": json.loads(before),
                "after": json.loads(after), "before_source": before,
            })
            edits.extend(entry_edits)
    if check:
        for name in GUARDS:
            print(f"{name}: {counts[name]} entries, {closed[name]} fail-closed")
            if 0 < counts[name] < expected_counts.get(name, 1):
                print(f"{name}: expected at least {expected_counts[name]} entries from the last apply")
    gaps = unparseable or any(
        counts[name] < max(1, expected_counts.get(name, 1)) or closed[name] < counts[name]
        for name in GUARDS
    )
    return patched(source, edits), changes, counts, int(gaps)


def undo(source, history):
    skipped = False
    for record in reversed(history):
        entries = {path: (start, end) for path, start, end in hook_entries(source)}
        edits = []
        for change in record["changes"]:
            path = tuple(change["path"])
            span = entries.get(path)
            if span is None or json.dumps(json.loads(source[slice(*span)]), sort_keys=True) != json.dumps(
                change["after"], sort_keys=True
            ):
                print(f"Skipped {display_path(path)}: current entry differs from recorded after")
                skipped = True
                continue
            edits.append((*span, change["before_source"]))
        source = patched(source, edits)
    return source, skipped


def patched(source, edits):
    for start, end, replacement in sorted(edits, reverse=True):
        source = source[:start] + replacement + source[end:]
    return source


class SettingsChanged(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


@contextmanager
def staged_write(path, contents, mode):
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(contents.encode("utf-8"))
            os.chmod(temporary, mode)
            stream.flush()
            os.fsync(stream.fileno())
        yield temporary
    finally:
        Path(temporary).unlink(missing_ok=True)


def verify_settings_hash(path, expected_hash):
    try:
        current_hash = digest(path.read_bytes())
    except FileNotFoundError:
        current_hash = None
    if current_hash != expected_hash:
        raise SettingsChanged(f"{path} changed since it was read")


def replace_settings(temporary, path, expected_hash):
    verify_settings_hash(path, expected_hash)
    os.replace(temporary, path)


def reject_constant(constant):
    raise ValueError(f"invalid JSON constant {constant}")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def switch_dir_override():
    override = os.environ.get("UJ_GUARDS_SWITCH_DIR_TEST")
    if override is None:
        return None
    path = Path(override).expanduser().resolve()
    # On POSIX, TMPDIR must not make an arbitrary location eligible.
    temp_root = Path("/tmp" if os.name == "posix" else tempfile.gettempdir()).resolve()
    if temp_root not in path.parents:
        raise ValueError("UJ_GUARDS_SWITCH_DIR_TEST must point below the system temp directory")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, default=Path.home() / ".claude/settings.json")
    actions = parser.add_mutually_exclusive_group(required=True)
    for action in ("apply", "check", "undo"):
        actions.add_argument(f"--{action}", action="store_true")
    args = parser.parse_args()
    try:
        switch_dir = switch_dir_override()
        settings = args.settings.expanduser()
        path = settings.resolve()
        with path.open("rb") as stream:
            original = stream.read()
            mode = stat.S_IMODE(os.fstat(stream.fileno()).st_mode)
        source = original.decode("utf-8")
        if not isinstance(json.loads(source, object_pairs_hook=unique_object,
                                     parse_constant=reject_constant), dict):
            raise ValueError("settings must be a JSON object")
        before_hash = digest(original)
        history = settings.with_name(settings.name + ".fail-closed-history.jsonl")
        history_source = history.read_text(encoding="utf-8") if history.exists() else ""
        records = [json.loads(line) for line in history_source.splitlines()]
        if args.undo:
            if not records:
                return 0
            result, skipped = undo(source, records)
        else:
            expected = records[-1].get("counts", {}) if records else {}
            result, changes, counts, status = apply_or_check(source, switch_dir, args.check, expected)
            if args.check:
                return status
        if args.apply:
            record = {
                "before_hash": before_hash, "after_hash": digest(result.encode("utf-8")),
                "changes": changes, "counts": counts,
            }
            with staged_write(history, history_source + json.dumps(record) + "\n", 0o600) as pending:
                if result != source:
                    with staged_write(path, result, mode) as updated:
                        replace_settings(updated, path, before_hash)
                else:
                    verify_settings_hash(path, before_hash)
                os.replace(pending, history)
            return 0
        if result != source:
            with staged_write(path, result, mode) as updated:
                replace_settings(updated, path, before_hash)
        if not skipped:
            archive = history.with_name(history.name + ".undone")
            index = 1
            while archive.exists():
                archive = history.with_name(f"{history.name}.{index}.undone")
                index += 1
            history.rename(archive)
    except SettingsChanged as exc:
        print(f"hooks_fail_closed: {exc}", file=sys.stderr)
        return 3
    except (OSError, ValueError, RecursionError, KeyError, TypeError) as exc:
        print(f"hooks_fail_closed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
