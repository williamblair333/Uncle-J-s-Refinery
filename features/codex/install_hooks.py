#!/usr/bin/env python3
"""Install or remove the Refinery Codex PreToolUse command hook."""

import json
import shlex

from common import HERE, codex_home, installer_args, read_optional, update, write_atomic

GUARD = "codex_file_guard.py"
SOURCES = {
    GUARD: HERE / GUARD,
    "agy_file_guard.py": HERE.parent / "antigravity" / "agy_file_guard.py",
    "permissions.json": HERE.parent / "antigravity" / "permissions.json",
}
MATCHER = "^(Bash|apply_patch)$"


def sync(home, *, uninstall=False):
    path = home / "hooks.json"
    original = read_optional(path)
    data = json.loads(original) if original and original.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("hooks.json must be a JSON object")
    events = data.get("hooks", {})
    if not isinstance(events, dict):
        raise ValueError("hooks.json hooks must be an object")
    groups = events.get("PreToolUse", [])
    if not isinstance(groups, list):
        raise ValueError("PreToolUse must be an array")

    directory = home / "refinery-guard"
    # Room message codex-029 supplies the hooks.json envelope and timeout.
    # https://learn.chatgpt.com/docs/hooks documents matcher names and command hooks.
    command = shlex.quote(str(directory / GUARD))
    entry = {"matcher": MATCHER,
             "hooks": [{"type": "command", "command": command, "timeout": 5}]}
    if uninstall:
        for group in groups[:]:
            if not isinstance(group, dict) or group.get("matcher") != MATCHER:
                continue
            handlers = group.get("hooks", [])
            remaining = [handler for handler in handlers if handler not in entry["hooks"]]
            if remaining == handlers:
                continue
            if remaining:
                group["hooks"] = remaining
            else:
                groups.remove(group)
        if "PreToolUse" in events:
            rendered = (json.dumps(data, indent=2) + "\n").encode()
            if json.loads(original) != data:
                update(path, original, rendered, backup=False)
        for name in SOURCES:
            (directory / name).unlink(missing_ok=True)
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
        return

    sources = {name: source.read_bytes() for name, source in SOURCES.items()}
    for name, content in sources.items():
        target = directory / name
        mode = 0o700 if name == GUARD else 0o600
        write_atomic(target, content, mode)
        target.chmod(mode)
    data.setdefault("hooks", events).setdefault("PreToolUse", groups)
    if not any(isinstance(group, dict) and group.get("matcher") == MATCHER
               and entry["hooks"][0] in group.get("hooks", []) for group in groups):
        groups.append(entry)
    if not original or not original.strip() or json.loads(original) != data:
        update(path, original, (json.dumps(data, indent=2) + "\n").encode())


if __name__ == "__main__":
    parser = installer_args(__doc__)
    args = parser.parse_args()
    try:
        sync(codex_home(), uninstall=args.uninstall)
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(1, f"Codex hooks installer: {exc}\n")
