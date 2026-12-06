"""Exercise fragment compilation from a temporary checkout."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "compile_fragments.py"


def run_compiler(root, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], cwd=root, capture_output=True, text=True,
    )


@pytest.fixture
def checkout(tmp_path):
    for doc in ("CHANGELOG", "HANDOFF"):
        (tmp_path / f"{doc}.md").write_text(f"# {doc}\n\nPreamble\n\n## Existing\n\nBody\n")
        folder = tmp_path / f"{doc.lower()}.d"
        folder.mkdir()
        (folder / "README.md").write_text("Instructions\n")
    return tmp_path


def test_compiles_newest_first_and_is_idempotent(checkout):
    changelog = checkout / "changelog.d"
    (changelog / "2026-12-01-first.md").write_text("## Older\n\nDetails\n\n")
    (changelog / "2026-12-06-a.md").write_text("## Same date A")
    (changelog / "2026-12-06-z.md").write_text("\n## Same date Z\n")
    (checkout / "handoff.d/2026-12-05-handoff.md").write_text("## Handoff\n")
    result = run_compiler(checkout)
    assert result.returncode == 0, result.stderr
    expected = {
        "CHANGELOG": "## Same date Z\n\n## Same date A\n\n## Older\n\nDetails\n\n",
        "HANDOFF": "## Handoff\n\n",
    }
    for _ in range(2):
        for doc, entries in expected.items():
            assert (checkout / f"{doc}.md").read_text() == (
                f"# {doc}\n\nPreamble\n\n{entries}## Existing\n\nBody\n"
            )
            assert [path.name for path in (checkout / f"{doc.lower()}.d").iterdir()] == ["README.md"]
        assert run_compiler(checkout).returncode == 0
    assert run_compiler(checkout, "--check").returncode == 0


@pytest.mark.parametrize("args,code", [(("--dry-run",), 0), (("--check",), 1), (("--check", "--dry-run"), 1)])
def test_read_only_modes_report_pending_entries(checkout, args, code):
    fragment = checkout / "changelog.d/2026-12-06-entry.md"
    fragment.write_text("## Entry\n")
    before = {path: path.read_bytes() for path in checkout.rglob("*") if path.is_file()}
    result = run_compiler(checkout, *args)
    assert result.returncode == code
    assert "CHANGELOG.md" in result.stdout
    assert fragment.name in result.stdout
    assert {path: path.read_bytes() for path in checkout.rglob("*") if path.is_file()} == before


def test_compiles_into_doc_without_entry_heading(checkout):
    doc = checkout / "HANDOFF.md"
    doc.write_text("# Handoff\n")
    (checkout / "handoff.d/2026-12-06-entry.md").write_text("## First entry")
    assert run_compiler(checkout).returncode == 0
    assert doc.read_text() == "# Handoff\n\n## First entry\n"
