"""install.sh installs the memweave venv's packages at pinned versions (STANDARDS deps-locked-and-committed).

2026-12-06: memweave, onnxruntime, tokenizers and numpy were installed unpinned, so each fresh install could
pull versions nobody had run; only mcp was pinned.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def memweave_install_args():
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    m = re.search(r'uv pip install --python "\$STACK_ROOT/\.venv-memweave/bin/python" \\\n\s+([^\n]+)', text)
    assert m, "the .venv-memweave install line moved; update this test"
    return m.group(1).split()


def test_every_memweave_venv_package_is_pinned():
    args = memweave_install_args()
    assert args, "no packages on the memweave install line"
    unpinned = [a for a in args if not re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][A-Za-z0-9.+-]*", a)]
    assert unpinned == []


def test_the_packages_memweave_needs_are_listed():
    names = {a.split("==")[0] for a in memweave_install_args()}
    assert {"memweave", "onnxruntime", "tokenizers", "numpy", "mcp"} <= names
