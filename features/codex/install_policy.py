#!/usr/bin/env python3
"""Install or restore the Codex user policy."""

from common import HERE, codex_home, installer_args, read_optional, write_atomic


def sync(home, *, uninstall=False):
    path = home / "AGENTS.md"
    backup = home / "AGENTS.md.refinery.bak"
    installed = home / ".refinery-AGENTS.md"
    policy = (HERE / "AGENTS.md").read_bytes()
    previous = read_optional(path)
    owned = read_optional(installed)
    if owned is not None and previous not in (owned, policy):
        raise ValueError(f"{path} was edited after installation; save or merge your edits first")
    if uninstall:
        if owned is not None:
            saved = read_optional(backup)
            if saved is None:
                path.unlink(missing_ok=True)
            else:
                write_atomic(path, saved)
                backup.unlink()
            installed.unlink()
    else:
        if owned is None and previous is not None:
            if backup.exists() and read_optional(backup) != previous:
                raise ValueError(f"Existing policy backup at {backup}")
            write_atomic(backup, previous)
        write_atomic(installed, policy)
        write_atomic(path, policy)


if __name__ == "__main__":
    parser = installer_args(__doc__)
    args = parser.parse_args()
    try:
        sync(codex_home(), uninstall=args.uninstall)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Codex policy installer: {exc}\n")
