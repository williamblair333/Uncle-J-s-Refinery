"""Exercise fragment compilation from a temporary checkout."""

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "compile_fragments.py"


def marker(name, entry):
    digest = hashlib.sha256(entry.encode("utf-8")).hexdigest()[:12]
    return f"<!-- fragment: {name} sha256:{digest} -->"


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
        "CHANGELOG": (
            "<!-- fragment: 2026-12-06-z.md sha256:0bd2596dd689 -->\n## Same date Z\n\n"
            "<!-- fragment: 2026-12-06-a.md sha256:dec3cac7108c -->\n## Same date A\n\n"
            "<!-- fragment: 2026-12-01-first.md sha256:604c48a69b32 -->\n## Older\n\nDetails\n\n"
        ),
        "HANDOFF": "<!-- fragment: 2026-12-05-handoff.md sha256:8eb2be3fef40 -->\n## Handoff\n\n",
    }
    for _ in range(2):
        for doc, entries in expected.items():
            assert (checkout / f"{doc}.md").read_text() == (
                f"# {doc}\n\nPreamble\n\n{entries}## Existing\n\nBody\n"
            )
            assert [path.name for path in (checkout / f"{doc.lower()}.d").iterdir()] == ["README.md"]
        assert run_compiler(checkout).returncode == 0
    assert run_compiler(checkout, "--check").returncode == 0


@pytest.mark.parametrize("example", ["legacy", "backticks", "tildes", "wrong-hash"])
def test_marker_example_does_not_consume_pending_fragment(checkout, example):
    doc = checkout / "CHANGELOG.md"
    fragment = checkout / "changelog.d/2026-12-06-x.md"
    entry = "## Real entry\n\nDetails"
    expected_marker = marker(fragment.name, entry)
    examples = {
        "legacy": f"```markdown\n<!-- fragment: {fragment.name} -->\n```",
        "backticks": f"````markdown\n```\n{expected_marker}\n````",
        "tildes": f"~~~markdown\n{expected_marker}\n~~~",
        "wrong-hash": f"<!-- fragment: {fragment.name} sha256:000000000000 -->",
    }
    original = f"# Changelog\n\n{examples[example]}\n"
    doc.write_text(original)
    fragment.write_bytes(b"\r\n## Real entry\r\n\r\nDetails\r\n")

    result = run_compiler(checkout)
    assert result.returncode == 0, result.stderr
    assert f"{expected_marker}\n{entry}\n" in doc.read_text()
    assert examples[example] in doc.read_text()
    assert not fragment.exists()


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
    assert doc.read_text() == "# Handoff\n\n<!-- fragment: 2026-12-06-entry.md sha256:145045e081f2 -->\n## First entry\n"


@pytest.mark.parametrize("ending", [b"\n\n## Existing\n", b" \t\r\n\r\n"])
def test_retry_removes_fragment_already_in_document(checkout, ending):
    doc = checkout / "CHANGELOG.md"
    doc.write_bytes(b"# Changelog\r\n\r\n<!-- fragment: retry.md sha256:1f438f78ae79 -->\r\n## Entry\r\n\r\nDetails" + ending)
    before = doc.read_bytes()
    fragment = checkout / "changelog.d/retry.md"
    fragment.write_text("## Entry\n\nDetails\n")
    assert run_compiler(checkout).returncode == 0
    assert doc.read_bytes() == before
    assert not fragment.exists()


def test_retry_inserts_fragment_that_matches_only_the_start_of_an_entry(checkout):
    doc = checkout / "CHANGELOG.md"
    fragment = checkout / "changelog.d/entry.md"
    entry = "## Old\n\nDetails\n"
    doc.write_text("# Changelog\n\n" + entry + "More\n")
    fragment.write_text(entry)

    result = run_compiler(checkout)
    assert result.returncode == 0, result.stderr
    assert doc.read_text() == f"# Changelog\n\n{marker(fragment.name, entry[:-1])}\n" + entry + "\n" + entry + "More\n"
    assert not fragment.exists()


def test_inserts_fragment_matching_text_inside_fenced_block(checkout):
    doc = checkout / "CHANGELOG.md"
    fragment = checkout / "changelog.d/entry.md"
    entry = "## Example\n\nDetails\n"
    original = "# Changelog\n\n## Existing\n\n```markdown\n" + entry + "## Next example\n```\n"
    doc.write_text(original)
    fragment.write_text(entry)

    result = run_compiler(checkout)
    assert result.returncode == 0, result.stderr
    assert doc.read_text() == original.replace(
        "## Existing", f"{marker(fragment.name, entry[:-1])}\n" + entry + "\n## Existing", 1
    )
    assert not fragment.exists()


def test_retry_removes_marked_fragment_with_multiple_headings(checkout):
    doc = checkout / "CHANGELOG.md"
    fragment = checkout / "changelog.d/entry.md"
    entry = "## First\n\nDetails\n\n## Second\n\nMore details\n"
    original = f"# Changelog\n\n{marker(fragment.name, entry[:-1])}\n" + entry
    doc.write_text(original)
    fragment.write_text(entry)

    result = run_compiler(checkout)
    assert result.returncode == 0, result.stderr
    assert doc.read_text() == original
    assert not fragment.exists()


def test_compiler_places_marker_directly_above_fragment(checkout):
    doc = checkout / "CHANGELOG.md"
    fragment = checkout / "changelog.d/entry.md"
    fragment.write_text("## Entry\n")

    result = run_compiler(checkout)
    assert result.returncode == 0, result.stderr
    marked_entry = "<!-- fragment: entry.md sha256:db62e32bff97 -->\n## Entry\n"
    assert marked_entry in doc.read_text()

    (checkout / "changelog.d/new.md").write_text("## New entry\n")
    result = run_compiler(checkout)
    assert result.returncode == 0, result.stderr
    assert "<!-- fragment: new.md sha256:603f578e5f0c -->\n## New entry\n\n" + marked_entry in doc.read_text()


def test_compiles_duplicate_pending_fragments_once(checkout):
    doc = checkout / "CHANGELOG.md"
    before = doc.read_text()
    first = checkout / "changelog.d/2026-12-06-entry.md"
    duplicate = checkout / "changelog.d/2026-12-05-duplicate.md"
    for path in (first, duplicate):
        path.write_text("## Entry\n\nDetails\n")

    result = run_compiler(checkout)
    assert result.returncode == 0, result.stderr
    assert doc.read_text() == before.replace(
        "## Existing", marker(first.name, "## Entry\n\nDetails") + "\n## Entry\n\nDetails\n\n## Existing"
    )
    assert not first.exists()
    assert not duplicate.exists()
    assert any(duplicate.name in line and "duplicate" in line.lower() for line in result.stdout.splitlines())


def test_preserves_crlf_in_target_document(checkout):
    doc = checkout / "CHANGELOG.md"
    doc.write_bytes(b"# Changelog\r\n\r\n## Existing\r\n")
    (checkout / "changelog.d/entry.md").write_bytes(b"## Entry\n\nDetails\n")
    assert run_compiler(checkout).returncode == 0
    assert doc.read_bytes() == (
        b"# Changelog\r\n\r\n<!-- fragment: entry.md sha256:1f438f78ae79 -->\r\n"
        b"## Entry\r\n\r\nDetails\r\n\r\n## Existing\r\n"
    )


def test_failed_atomic_replace_leaves_document_and_fragment(checkout, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    import compile_fragments

    monkeypatch.chdir(checkout)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    doc = checkout / "CHANGELOG.md"
    before = doc.read_bytes()
    fragment = checkout / "changelog.d/entry.md"
    fragment.write_text("## Entry\n")

    def fail_replace(source, destination):
        assert Path(source).resolve().parent == doc.parent
        assert Path(destination).resolve() == doc
        assert b"## Entry\n" in Path(source).read_bytes()
        assert doc.read_bytes() == before
        assert fragment.exists()
        raise OSError("replace interrupted")

    monkeypatch.setattr("os.replace", fail_replace)
    with pytest.raises(OSError, match="replace interrupted"):
        compile_fragments.main()
    assert doc.read_bytes() == before
    assert fragment.read_text() == "## Entry\n"


@pytest.mark.parametrize("recipe,code", [("changelog", 0), ("changelog-check", 1)])
def test_just_recipes_forward_arguments(checkout, recipe, code):
    just = shutil.which("just")
    if just is None:
        pytest.skip("just is unavailable")
    (checkout / "justfile").write_bytes((SCRIPT.parents[1] / "justfile").read_bytes())
    (checkout / "scripts").symlink_to(SCRIPT.parent, target_is_directory=True)
    fragment = checkout / "changelog.d/entry.md"
    fragment.write_text("## Entry\n")
    result = subprocess.run(
        [just, recipe, "--dry-run"], cwd=checkout, capture_output=True, text=True,
    )
    assert result.returncode == code, result.stderr
    assert fragment.name in result.stdout
    assert fragment.exists()
