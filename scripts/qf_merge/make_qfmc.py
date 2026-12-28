"""Build ~/qfmc wrapper pinned to the current clean checkout."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

# A build must never write into the checkout it requires clean (12-19 ~/qfbg: an imported module's .pyc made the
# fresh worktree "dirty"). This file imports no repo module today; the guard keeps it that way for make_* callers.
sys.dont_write_bytecode = True

MANIFEST_FILES = (
    "config/qf-drift-repos.txt",
    "config/qf-gate-contexts.txt",
    "config/qf-oauth-client.txt",
    "scripts/qf_merge/deploy/qf-merge.service",
    "scripts/qf_merge/oauth_login.py",
    "scripts/qf_merge/deploy/qf-merge.timer",
    "scripts/qf_merge/qf_merge.py",
    "scripts/qf_merge/qfmc.py",
    "scripts/qf_merge/regent.py",
)

_SAFE_ROOT_RE = re.compile(r"^/[A-Za-z0-9_./-]+$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_GIT_ENV = {
    "PATH": "/usr/bin:/bin",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "LC_ALL": "C",
}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        env=_GIT_ENV,
        capture_output=True,
        text=True,
    )


def build(
    root: Path,
    template_path: Path | None = None,
    *,
    manifest_files: tuple[str, ...] = MANIFEST_FILES,
    script_rel: str = "scripts/qf_merge/qfmc.py",
    template_rel: str = "scripts/qf_merge/qfmc-wrapper.sh",
) -> str:
    """Render a wrapper (default qfmc-wrapper.sh) pinned to the clean git checkout at root.

    The keyword defaults are qfmc's; make_qfbg.py passes its own so both wrappers share this one checker."""
    if script_rel not in manifest_files:
        raise ValueError(f"script {script_rel} must be in the manifest")
    root = root.resolve()
    root_str = str(root)
    if not _SAFE_ROOT_RE.fullmatch(root_str):
        raise ValueError(
            f"unsafe repo root path (whitespace or metacharacters): {root_str!r}"
        )

    top = _git(root, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root:
        raise ValueError(f"not a git repository root: {root_str}")

    head_proc = _git(root, "rev-parse", "--verify", "HEAD")
    head = head_proc.stdout.strip()
    if head_proc.returncode != 0 or not _HEX40_RE.fullmatch(head):
        raise ValueError(f"cannot resolve HEAD in {root_str}: {head_proc.stderr.strip()}")

    status = _git(root, "status", "--porcelain", "--ignored", "--untracked-files=all")
    if status.returncode != 0:
        raise ValueError(f"git status failed in {root_str}: {status.stderr.strip()}")
    if status.stdout:
        raise ValueError("refusing to build from a dirty checkout")

    ls_files = _git(root, "ls-files", "-v")
    if ls_files.returncode != 0:
        raise ValueError(f"git ls-files failed in {root_str}: {ls_files.stderr.strip()}")
    flagged = [
        line[2:]
        for line in ls_files.stdout.splitlines()
        if len(line) > 2 and (line[0].islower() or line[0] == "S")
    ]
    if flagged:
        raise ValueError(
            "refusing to build with assume-unchanged or skip-worktree files: "
            + ", ".join(flagged[:5])
        )

    manifest_lines: list[str] = []
    script_digest = ""
    for rel in sorted(manifest_files):
        fpath = root / rel
        if not fpath.is_file():
            raise ValueError(f"missing required file: {rel}")
        digest = hashlib.sha256(fpath.read_bytes()).hexdigest()
        manifest_lines.append(f"{digest} {rel}")
        if rel == script_rel:
            script_digest = digest

    if template_path is None:
        template_path = root / template_rel
    if not template_path.is_file():
        raise ValueError(f"missing wrapper template: {template_path}")
    template = template_path.read_text(encoding="utf-8")

    replacements = {
        "@ROOT@": root_str,
        "@HEAD@": head,
        "@MANIFEST@": "\n".join(manifest_lines),
        "@SCRIPT@": str(root / script_rel),
        "@SHA256@": script_digest,
    }
    rendered = template
    for key, val in replacements.items():
        count = template.count(key)
        if count != 1:
            raise ValueError(
                f"expected exactly one {key} placeholder in template, found {count}"
            )
        if any(ch in val for ch in ("'", '"', "\\", "\0")):
            raise ValueError(f"unsafe character in {key} value")
        rendered = rendered.replace(key, val)
    return rendered


def main(argv: list[str] | None = None) -> int:
    if argv:
        print("usage: python3 scripts/qf_merge/make_qfmc.py", file=sys.stderr)
        return 2
    try:
        rendered = build(Path(os.getcwd()))
    except ValueError as exc:
        print(f"make_qfmc: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
