#!/usr/bin/env python3
"""Preview or remove clean Git worktrees whose commits are merged."""

import argparse
from contextvars import ContextVar
import glob
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import tempfile


_git_identity = ContextVar("_git_identity", default=None)


class RootOwnedRepository(Exception):
    pass


def common_git_dir(repo):
    checkout = Path(repo).resolve()
    for directory in (checkout, *checkout.parents):
        git_dir = directory / ".git"
        if git_dir.is_dir():
            break
        if git_dir.is_file():
            marker = git_dir.read_bytes().removesuffix(b"\n").removesuffix(b"\r")
            if not marker.startswith(b"gitdir: "):
                raise OSError(f"Invalid Git directory pointer: {git_dir}")
            git_dir = (directory / os.fsdecode(marker[len(b"gitdir: "):])).resolve()
            break
    else:
        raise OSError(f"Could not find a Git directory for {repo}")

    try:
        common = (git_dir / "commondir").read_bytes().removesuffix(b"\n").removesuffix(b"\r")
    except FileNotFoundError:
        return git_dir.resolve()
    return (git_dir / os.fsdecode(common)).resolve()


def git_identity(repo):
    if os.geteuid() != 0:
        return {}
    uid = os.stat(common_git_dir(repo)).st_uid
    if uid == 0:
        raise RootOwnedRepository("repository is owned by root; refusing to run git as root")
    try:
        owner = pwd.getpwuid(uid)
    except KeyError as exc:
        raise OSError(f"No user account for repository owner UID {uid}") from exc
    env = dict(os.environ, HOME=owner.pw_dir)
    # Use the repository discovered from --repo for both ownership and Git operations.
    env.pop("GIT_DIR", None)
    env.pop("GIT_COMMON_DIR", None)
    return dict(user=uid, group=owner.pw_gid, extra_groups=[], env=env)


def git_options(repo):
    identity = _git_identity.get()
    return git_identity(repo) if identity is None else identity


def git(repo, *args):
    return subprocess.run(
        ["git", "--no-optional-locks", "-C", repo, *args],
        capture_output=True, encoding=sys.getfilesystemencoding(), errors="surrogateescape",
        **git_options(repo),
    )


def worktrees(repo):
    result = git(repo, "worktree", "list", "--porcelain", "-z")
    result.check_returncode()
    for record in result.stdout.split("\0\0"):
        if record:
            yield dict(field.partition(" ")[::2] for field in record.split("\0") if field)


def _is_cache(name: str) -> bool:
    """A regenerable Python cache entry: __pycache__/ contents, *.pyc, or .pytest_cache/."""
    parts = name.rstrip("/").split("/")
    return (
        "__pycache__" in parts or parts[0] == ".pytest_cache" or name.endswith(".pyc")
    )


def _has_symlink(root: Path, name: str) -> bool:
    """True if any component of root/name (below root) is a symlink."""
    current = root
    for part in name.rstrip("/").split("/"):
        current = current / part
        if current.is_symlink():
            return True
    return False


def find_in_use_pid(worktree_path, proc_root="/proc"):
    """Return the lowest PID whose cwd is inside worktree_path, or None."""
    resolved = worktree_path.resolve()
    try:
        entries = sorted(
            (e for e in os.scandir(proc_root) if e.name.isdigit()),
            key=lambda e: int(e.name),
        )
    except OSError:
        return None
    for entry in entries:
        try:
            target = os.readlink(os.path.join(entry.path, "cwd"))
        except OSError:
            continue
        cwd = Path(target).resolve()
        if cwd == resolved or resolved in cwd.parents:
            return int(entry.name)
    return None


def uninspectable_pids(proc_root="/proc"):
    """PIDs of other non-root users whose cwd this user can't read (e.g. the `agent` user's
    sessions). Their worktrees can't be protected, so --apply must not run while they exist."""
    me = os.getuid()
    try:
        entries = [e for e in os.scandir(proc_root) if e.name.isdigit()]
    except OSError:
        return ["<proc unreadable>"]
    hidden = []
    for entry in entries:
        try:
            os.readlink(os.path.join(entry.path, "cwd"))
            continue
        except FileNotFoundError:
            continue  # process exited
        except OSError:
            pass
        try:
            with open(os.path.join(entry.path, "status"), encoding="utf-8") as status:
                uid_line = next((line for line in status if line.startswith("Uid:")), "")
            uid = int(uid_line.split()[1])
        except (OSError, ValueError, IndexError):
            hidden.append(entry.name)  # can't tell who owns it: count it
            continue
        # Login users only (UID_MIN 1000, not nobody): system daemons such as postgres or
        # chronyd never work in a worktree, and would otherwise block --apply forever.
        if uid >= 1000 and uid not in (me, 65534):
            hidden.append(entry.name)
    return hidden


def classify(tree, repo, checkout, base, main, proc_root="/proc"):
    path = Path(tree["worktree"])
    if main:
        return "main", []
    if "locked" in tree:
        return "locked", []
    if path.resolve() == checkout:
        return "current checkout", []
    if "prunable" in tree or "bare" in tree or not path.is_dir():
        return "unavailable", []
    pid = find_in_use_pid(path, proc_root=proc_root)
    if pid is not None:
        return f"in use by pid {pid}", []

    status = git(path, "status", "--porcelain", "-z", "--ignored",
                 "--untracked-files=all", "--ignore-submodules=none")
    if status.returncode:
        return "status failed", []
    exclusions = set()
    for entry in status.stdout.split("\0")[:-1]:
        name = entry[3:]
        if entry[:3] in ("?? ", "!! ") and name in (".venv", ".venv-memweave") \
                and (path / name).is_symlink():
            exclusions.add("/" + name)
        elif entry.startswith("!! ") and _is_cache(name) and not _has_symlink(path, name):
            # Regenerable Python caches; anything else ignored (state/ logs, a real .venv/) is kept.
            continue
        elif (
            (entry.startswith("?? .first-run-gate/") or entry.startswith("!! .first-run-gate/"))
            and not (path / ".first-run-gate").is_symlink()
        ):
            exclusions.add("/.first-run-gate/")
        else:
            return "dirty", []

    tip = tree.get("HEAD")
    if not tip or ("branch" not in tree and "detached" not in tree):
        return "unknown HEAD", []
    if tip == base:
        return "no commits beyond base", []
    ancestry = git(repo, "merge-base", "--is-ancestor", tip, base)
    if ancestry.returncode:
        return ("unmerged" if ancestry.returncode == 1 else "ancestry check failed"), []

    merged = "merged"
    if "branch" in tree:
        upstream = git(repo, "for-each-ref", "--format=%(upstream:track)", tree["branch"])
        if upstream.stdout.strip() == "[gone]":
            merged = "merged, upstream gone"
    return merged, sorted(exclusions)


def remove_worktree(repo, path, exclusions):
    if not exclusions:
        return git(repo, "worktree", "remove", "--", path)

    # Git checks untracked files again during removal. Supply the exceptions
    # for this command only, preserving the existing global ignore rules.
    identity = git_options(repo)
    configured = git(path, "config", "--path", "--get", "core.excludesFile")
    if configured.returncode == 0:
        existing = Path(configured.stdout.removesuffix("\n"))
        if not existing.is_absolute():
            existing = Path(path) / existing
    else:
        env = identity.get("env", os.environ)
        home = Path(env["HOME"]) if identity else Path.home()
        config_home = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
        existing = config_home / "git" / "ignore"

    if identity:
        # Read the Git-configured path with the same permissions as Git.
        original = subprocess.run(
            [sys.executable, "-I", "-c",
             "from pathlib import Path; import sys; path = Path(sys.argv[1]); "
             "sys.stdout.buffer.write(path.read_bytes() if path.is_file() else b'')",
             existing],
            check=True, capture_output=True, **identity,
        ).stdout
    else:
        original = existing.read_bytes() if existing.is_file() else b""

    with tempfile.TemporaryDirectory(prefix="worktree-cleanup-") as temp:
        ignore_file = Path(temp) / "exclude"
        ignore_file.write_bytes(original + b"\n" + "\n".join(exclusions).encode() + b"\n")
        if identity:
            os.chown(ignore_file, identity["user"], identity["group"])
            os.chown(temp, identity["user"], identity["group"])
        return git(repo, "-c", f"core.excludesFile={ignore_file}", "worktree", "remove", "--", path)


def read_pins(patterns, *, strict):
    files = {Path(name) for pattern in patterns for name in glob.iglob(pattern)}
    pins = {}
    for file in sorted(files):
        try:
            if not stat.S_ISREG(file.stat().st_mode):
                continue
            with file.open("rb") as stream:
                content = os.fsdecode(stream.read(1024 * 1024))
        except OSError as exc:
            message = f"Cannot read pin file {file}: {exc}"
            if strict:
                raise OSError(message) from exc
            print(f"WARNING: {message}", file=sys.stderr)
            continue

        # Keep the literal text for paths containing spaces. Resolve simple
        # absolute path tokens once per scan to recognize symlink aliases.
        targets = set()
        for token in re.finditer(r"""(?<![\w./+-])/[^\s"'\x60();,:\x00]+""", content):
            try:
                targets.add(Path(token.group()).resolve())
            except (OSError, RuntimeError):
                continue
        pins[file] = content, targets
    return pins


def pin_reason(path, pins):
    if not pins:
        return None
    resolved = Path(path).resolve()
    names = "|".join(map(re.escape, {path, str(resolved)}))
    direct = re.compile(r"""(?<![\w./+-])(?:""" + names + r""")(?=$|[/\s"'\x60);,:\]}\x00])""")
    files = sorted({
        file.name for file, (content, targets) in pins.items()
        if direct.search(content) or any(t == resolved or resolved in t.parents for t in targets)
    })
    return "pinned by " + ", ".join(files) if files else None


def apply(repo, checkout, base, candidates, pin_patterns, proc_root="/proc"):
    failed = False
    for tree in candidates:
        path = tree["worktree"]
        ref = tree.get("branch")
        tip = tree["HEAD"]
        # Recheck the reported path, HEAD, lock, live session and status before each removal.
        current = next((entry for entry in worktrees(repo) if entry["worktree"] == path), None)
        if current != tree:
            print(f"Skipped {path!r}: worktree changed", file=sys.stderr)
            failed = True
            continue
        reason, exclusions = classify(current, repo, checkout, base, main=False, proc_root=proc_root)
        if reason.startswith("merged"):
            reason = pin_reason(path, read_pins(pin_patterns, strict=True)) or reason
        if not reason.startswith("merged"):
            print(f"Skipped {path!r}: {reason}", file=sys.stderr)
            failed = True
            continue

        try:
            removed = remove_worktree(repo, path, exclusions)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"Could not remove {path!r}: {exc}", file=sys.stderr)
            failed = True
            continue
        if removed.returncode:
            print(f"Could not remove {path!r}: {removed.stderr.strip()}", file=sys.stderr)
            failed = True
            continue
        print(f"Removed worktree {path!r} at {tip}")
        if ref:
            branch = ref.removeprefix("refs/heads/")
            if git(repo, "rev-parse", "--verify", ref).stdout.strip() != tip:
                print(f"Kept branch {branch}: tip changed", file=sys.stderr)
                failed = True
                continue
            deleted = git(repo, "branch", "-d", "--", branch)
            if deleted.returncode:
                print(f"Kept branch {branch}: {deleted.stderr.strip()}", file=sys.stderr)
                failed = True
            else:
                print(f"Deleted branch {branch} at {tip}")
    return int(failed)


def main(argv=None, proc_root="/proc"):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="fetch origin and perform cleanup")
    parser.add_argument("--pins", action="append", metavar="GLOB",
                        help="launcher files to check (repeatable, default: ~/qf*)")
    parser.add_argument("--base", default="origin/main", help="base ref (default: origin/main)")
    parser.add_argument("--repo", default=".", help="checkout to inspect (default: current directory)")
    args = parser.parse_args(argv)
    if not args.base.startswith("origin/"):
        parser.error("--base must start with 'origin/'")

    identity_token = None
    try:
        identity_token = _git_identity.set(git_identity(args.repo))
        identity = git_options(args.repo)
        home = identity["env"]["HOME"] if identity else str(Path.home())
        pin_patterns = [
            glob.escape(home) + pattern[1:] if pattern.startswith("~/") else os.path.expanduser(pattern)
            for pattern in args.pins or ["~/qf*"]
        ]
        pins = read_pins(pin_patterns, strict=args.apply)
        root = git(args.repo, "rev-parse", "--show-toplevel")
        root.check_returncode()
        checkout = Path(root.stdout.removesuffix("\n")).resolve()
        if args.apply:
            git(args.repo, "fetch", "-q", "origin").check_returncode()
        base = git(args.repo, "rev-parse", "--verify", "--end-of-options", f"{args.base}^{{commit}}")
        base.check_returncode()
        base_tip = base.stdout.strip()

        candidates = []
        kept = 0
        for index, tree in enumerate(worktrees(args.repo)):
            reason = pin_reason(tree["worktree"], pins)
            if not reason:
                reason, _ = classify(tree, args.repo, checkout, base_tip, main=index == 0, proc_root=proc_root)
            if reason.startswith("merged"):
                action = "REMOVE"
                candidates.append(tree)
            else:
                action = "KEEP"
                kept += 1
            path = tree["worktree"].replace("\n", r"\n").replace("\r", r"\r")
            branch = tree.get("branch", "(detached)" if "detached" in tree else "-")
            branch = branch.removeprefix("refs/heads/")
            print(f"{action} {path} {branch} {reason} sha={tree.get('HEAD', '-')}")
        print(f"Summary: {kept} KEEP, {len(candidates)} REMOVE", flush=True)
        hidden = uninspectable_pids(proc_root)
        if hidden:
            print(f"WARNING: {len(hidden)} processes of other users can't be inspected; "
                  "run as root or stop them before --apply", flush=True)
            if args.apply:
                print("Refusing --apply: a worktree in use by those processes can't be detected.",
                      file=sys.stderr)
                return 2
        if args.apply:
            return apply(args.repo, checkout, base_tip, candidates, pin_patterns, proc_root=proc_root)
        return 0
    except RootOwnedRepository as exc:
        print(exc, file=sys.stderr)
        return 2
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Worktree cleanup failed: {getattr(exc, 'stderr', None) or exc}", file=sys.stderr)
        return 1
    finally:
        if identity_token is not None:
            _git_identity.reset(identity_token)


if __name__ == "__main__":
    sys.exit(main())
