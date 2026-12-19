"""Build ~/qfbg pinned to the current clean checkout: `python3 scripts/qf_bg/make_qfbg.py > ~/qfbg.new`."""
from __future__ import annotations

import os
from pathlib import Path
import sys

# Importing make_qfmc would write scripts/qf_merge/__pycache__/*.pyc into the very checkout build() then refuses as
# dirty (12-19: the first ~/qfbg build needed PYTHONDONTWRITEBYTECODE=1). Set before the import.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qf_merge"))
from make_qfmc import build  # noqa: E402  (the same clean-checkout + manifest checker as ~/qfmc)

MANIFEST_FILES = (
    "config/qf-oauth-client.txt",
    "docs/quality-framework/break_glass.py",
    "scripts/qf_bg/qfbg.py",
    "scripts/qf_merge/oauth_login.py",
    "scripts/qf_merge/qfmc.py",
)
SCRIPT = "scripts/qf_bg/qfbg.py"
TEMPLATE = "scripts/qf_bg/qfbg-wrapper.sh"


def render(root: Path, template_path: Path | None = None) -> str:
    return build(root, template_path, manifest_files=MANIFEST_FILES, script_rel=SCRIPT, template_rel=TEMPLATE)


def main(argv: list[str] | None = None) -> int:
    if argv:
        print("usage: python3 scripts/qf_bg/make_qfbg.py", file=sys.stderr)
        return 2
    try:
        rendered = render(Path(os.getcwd()))
    except ValueError as exc:
        print(f"make_qfbg: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
