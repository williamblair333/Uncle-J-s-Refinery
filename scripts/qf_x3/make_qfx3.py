"""Build ~/qfx3 pinned to the current clean checkout: `python3 scripts/qf_x3/make_qfx3.py > ~/qfx3.new`."""
from __future__ import annotations

import os
from pathlib import Path
import sys

# Importing make_qfmc would write a .pyc into the checkout build() then refuses as dirty (#824). Set before the import.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qf_merge"))
from make_qfmc import build  # noqa: E402  (the same clean-checkout + manifest checker as ~/qfmc and ~/qfbg)

MANIFEST_FILES = (
    "config/qf-oauth-client.txt",
    "scripts/gitea_pr.py",              # approval-watch imports it; check runs approval-watch from the checkout
    "scripts/qf_approval_watch.py",
    "scripts/qf_merge/oauth_login.py",
    "scripts/qf_merge/qfmc.py",
    "scripts/qf_x3/cred_step.py",
    "scripts/qf_x3/qfx3.py",
    "scripts/qf_x3/sudoers_edit.py",
)
SCRIPT = "scripts/qf_x3/qfx3.py"
TEMPLATE = "scripts/qf_x3/qfx3-wrapper.sh"


def render(root: Path, template_path: Path | None = None) -> str:
    return build(root, template_path, manifest_files=MANIFEST_FILES, script_rel=SCRIPT, template_rel=TEMPLATE)


def main(argv: list[str] | None = None) -> int:
    if argv:
        print("usage: python3 scripts/qf_x3/make_qfx3.py", file=sys.stderr)
        return 2
    try:
        rendered = render(Path(os.getcwd()))
    except ValueError as exc:
        print(f"make_qfx3: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
