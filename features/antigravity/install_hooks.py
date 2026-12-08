#!/usr/bin/env python3
"""Install the agy file guard (agy_file_guard.py) as an Antigravity PreToolUse hook.

agy loads global hooks from ~/.gemini/config/hooks.json. ask_agy jobs run inside
agy-jail, which mounts ~/.gemini read-only but binds only the job's own repo, so a hook
pointing into this checkout would be missing in jobs for other projects. This script
therefore copies the guard and permissions.json into ~/.gemini/config/refinery-file-guard/
and points the hook there. Re-run features/antigravity/install.sh after permissions.json
or the guard changes; the copy does not follow git pull.

Only the "refinery-file-guard" key of hooks.json is touched; other hooks are kept.
Writes are atomic; hooks.json gets a .bak when its content changes. Re-running with no
change leaves every file byte-identical.

Usage: install_hooks.py [--config-dir DIR] [--uninstall]
"""
import argparse
import json
import os
import shlex
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = Path.home() / ".gemini" / "config"
HOOK_NAME = "refinery-file-guard"
FILES = ("agy_file_guard.py", "permissions.json")
MATCHER = "read_file|write_file|edit_file|run_command"
TIMEOUT = 5


def _write_atomic(target: Path, data: bytes, mode: int) -> bool:
    """Write data to target atomically; return False when it already held exactly that."""
    if target.is_file() and target.read_bytes() == data:
        return False
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, mode)
    os.replace(tmp, target)
    return True


def _load_hooks(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    data = json.loads(raw) if raw else {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def _save_hooks(path: Path, data: dict) -> bool:
    text = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    if path.is_file() and path.read_bytes() == text:
        return False
    if path.is_file():
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    return _write_atomic(path, text, 0o644)


def hook_entry(guard_dir: Path) -> dict:
    cmd = " ".join(shlex.quote(p) for p in (
        "python3", str(guard_dir / "agy_file_guard.py"),
        "--permissions", str(guard_dir / "permissions.json")))
    return {"PreToolUse": [{"matcher": MATCHER,
                            "hooks": [{"type": "command", "command": cmd, "timeout": TIMEOUT}]}]}


def install(config_dir: Path, source_dir: Path = HERE) -> list[str]:
    """Copy the guard + policy and merge the hook entry. Returns what changed."""
    changed = []
    guard_dir = config_dir / HOOK_NAME
    guard_dir.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        if _write_atomic(guard_dir / name, (source_dir / name).read_bytes(), 0o644):
            changed.append(str(guard_dir / name))
    hooks_path = config_dir / "hooks.json"
    data = _load_hooks(hooks_path)
    data[HOOK_NAME] = hook_entry(guard_dir)
    if _save_hooks(hooks_path, data):
        changed.append(str(hooks_path))
    return changed


def uninstall(config_dir: Path) -> list[str]:
    """Remove the hook entry and the copied guard. Other hooks stay."""
    changed = []
    hooks_path = config_dir / "hooks.json"
    if hooks_path.is_file():
        data = _load_hooks(hooks_path)
        if data.pop(HOOK_NAME, None) is not None and _save_hooks(hooks_path, data):
            changed.append(str(hooks_path))
    guard_dir = config_dir / HOOK_NAME
    for name in FILES:
        p = guard_dir / name
        if p.is_file():
            p.unlink()
            changed.append(str(p))
    if guard_dir.is_dir() and not any(guard_dir.iterdir()):
        guard_dir.rmdir()
    return changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config-dir", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args(argv)
    changed = uninstall(args.config_dir) if args.uninstall else install(args.config_dir)
    verb = "removed" if args.uninstall else "installed"
    print(f"{HOOK_NAME} {verb}: " + (", ".join(changed) if changed else "no change"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
