"""Merge the context status line and prompt hook into global Claude settings."""

import argparse
import os
import shlex
import shutil
from pathlib import Path

from common import SCRIPT_DIR, atomic_write, load_object

STATUS_MARKER = "# refinery:context-pct-statusline"
HOOK_MARKER = "# refinery:context-pct-prompt"


def previous_status_command(command):
    if command.endswith(f" {STATUS_MARKER}"):
        # Unwrap our earlier install, including one installed from another checkout.
        argv = shlex.split(command, comments=True)
        if len(argv) in (2, 3) and Path(argv[1]).name == "statusline.py":
            return argv[2] if len(argv) == 3 else None
    return command


def update(settings, install):
    status = settings.get("statusLine", {})
    if status.get("type", "command") != "command":
        raise ValueError("unsupported statusLine type")
    command = status.get("command", "")
    previous = previous_status_command(command)
    if install:
        argv = ["python3", str(SCRIPT_DIR / "statusline.py")]
        if previous:
            argv.append(previous)
        settings["statusLine"] = {**status, "type": "command",
                                  "command": f"{shlex.join(argv)} {STATUS_MARKER}"}
    elif previous != command:
        if previous:
            settings["statusLine"]["command"] = previous
        else:
            settings.pop("statusLine")

    hooks = settings.get("hooks", {})
    groups = []
    for group in hooks.get("UserPromptSubmit", []):
        kept = [hook for hook in group["hooks"] if not hook.get("command", "").endswith(f" {HOOK_MARKER}")]
        if kept:
            groups.append({**group, "hooks": kept})
    if install:
        command = shlex.join(["python3", str(SCRIPT_DIR / "prompt_hook.py")])
        groups.append({"hooks": [{"type": "command", "command": f"{command} {HOOK_MARKER}", "timeout": 5}]})
    if groups:
        hooks["UserPromptSubmit"] = groups
        settings["hooks"] = hooks
    else:
        hooks.pop("UserPromptSubmit", None)
        if not hooks:
            settings.pop("hooks", None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "install", "uninstall"])
    args = parser.parse_args()
    directory = Path(os.environ.get("CLAUDE_HOME") or "~/.claude").expanduser()
    path = (directory / "settings.json").resolve()
    try:
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raw = "{}"
        settings = load_object(raw)
        update(settings, args.action != "uninstall")
        changed = settings != load_object(raw)
        if args.action == "check":
            print("missing" if changed else "installed")
        elif changed:
            if path.exists():
                shutil.copy2(path, path.with_name("settings.json.bak"))
            atomic_write(path, settings)
    except (OSError, AttributeError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f"context-pct settings: {exc}\n")


if __name__ == "__main__":
    main()
