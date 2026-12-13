#!/usr/bin/env python3
"""Install the Refinery rules block into agy's global rules file (~/.gemini/GEMINI.md).

The file is user-owned, so only the text between the block's start and end markers is
ever replaced; everything else is kept. First install appends the block. A .bak of the
previous file is kept and the write is atomic. `{STACK_ROOT}` in the block is replaced
with this repo's path, `{POLICY}` with the policy copy below.

The block includes a trimmed copy of CLAUDE.md at ~/.gemini/uncle-j-policy.md, not the
repo file: agy caps a global rule at ~24,000 characters and was cutting the end off
(11-29: "Global rule truncated from 24389 characters to 24002"), and agy-jail mounts
~/.gemini in every job while the repo's CLAUDE.md was readable only in Refinery jobs.
The copy drops HTML comments and the Claude-only install note. ask_agy refreshes it
before each job when its content differs (sync_policy).

Usage: install_rules.py [--target PATH] [--block PATH] [--uninstall]
"""
import argparse
import os
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STACK_ROOT = HERE.parent.parent
DEFAULT_TARGET = Path.home() / ".gemini" / "GEMINI.md"
POLICY_SRC = STACK_ROOT / "CLAUDE.md"
POLICY = Path.home() / ".gemini" / "uncle-j-policy.md"
START = "<!-- UNCLE-J-AGY-START -->"
END = "<!-- UNCLE-J-AGY-END -->"
CAP = 24_000          # agy's per-rule character cap (rules.go, agy 1.5.15)


def render_policy(text: str) -> str:
    """CLAUDE.md as agy gets it: no claude-only regions, no HTML comments, no install note for ~/.claude."""
    text = re.sub(r"^<!-- claude-only -->.*?^<!-- /claude-only -->\n?", "", text, flags=re.M | re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"\n\*Install / verify.*?reverted\.\*\*?\*?\n", "\n", text, flags=re.S)
    return re.sub(r"\n{3,}", "\n\n", text).rstrip("\n") + "\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def sync_policy(src: Path = POLICY_SRC, dst: Path = POLICY) -> bool:
    """Write the trimmed policy copy when its content differs from src's. True when written.

    Compares content, not mtimes: a worktree's older CLAUDE.md or a render_policy change must
    still rewrite it (agy review, 11-29). ~22 KB per job.
    """
    src, dst = Path(src), Path(dst)
    try:
        new = render_policy(src.read_text(encoding="utf-8"))
        if dst.is_file() and dst.read_text(encoding="utf-8") == new:
            return False
        _write(dst, new)
        return True
    except OSError as e:     # a stale copy beats a failed job; say why
        print(f"install_rules: policy copy not refreshed: {e}", file=sys.stderr)
        return False


def render_block(block: str, policy: Path = POLICY) -> str:
    return block.replace("{STACK_ROOT}", str(STACK_ROOT)).replace("{POLICY}", str(policy))


def install(target: Path, block: str, start: str = START, end: str = END) -> None:
    target = Path(target)
    text = target.read_text(encoding="utf-8") if target.is_file() else ""
    pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.S)
    if block:
        new = pattern.sub(lambda _: block.strip(), text) if pattern.search(text) else (
            text.rstrip("\n") + ("\n\n" if text.strip() else "") + block.strip() + "\n")
    else:
        new = pattern.sub("", text).rstrip("\n") + "\n"
    if new == text:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        shutil.copy2(target, target.with_name(target.name + ".bak"))
    _write(target, new)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", type=Path, default=DEFAULT_TARGET)
    ap.add_argument("--block", type=Path, default=HERE / "rules-block.md")
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args(argv)
    policy = args.target.parent / POLICY.name    # next to --target, so a test target never touches ~/.gemini
    if args.uninstall:
        install(args.target, "")
        policy.unlink(missing_ok=True)
    else:
        sync_policy(dst=policy)
        install(args.target, render_block(args.block.read_text(encoding="utf-8"), policy))
    print(f"{'removed from' if args.uninstall else 'installed in'} {args.target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
