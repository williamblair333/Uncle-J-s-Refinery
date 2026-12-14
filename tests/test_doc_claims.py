"""Tests for the Markdown path and just recipe checker."""

import json
from pathlib import Path
import subprocess
import sys
from textwrap import dedent

from scripts import doc_claims


def _git_repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "scripts" / "memweave").mkdir(parents=True)
    (tmp_path / "scripts" / "memweave" / "mw_search.py").write_text("")
    (tmp_path / ".gitignore").write_text("state/\n*.env\n")
    (tmp_path / "justfile").write_text("test:\n    true\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    return tmp_path


def test_bare_names_partial_paths_ignored_files_and_mime(tmp_path):
    root = _git_repo(tmp_path)
    (root / "README.md").write_text(dedent("""\
        Run `mw_search.py` or `memweave/mw_search.py`; logs go to `state/delegate.jsonl` and `config/x.env`.
        Images are `image/png`. A sibling `../other-repo` and a gone file `gone.py`, then `just test` and `just nope`.
    """))
    _, misses = doc_claims.check(root)
    assert sorted(m.claim for m in misses) == ["../other-repo", "gone.py", "nope"]


def test_an_outside_repo_claim_does_not_break_the_ignore_check(tmp_path):
    root = _git_repo(tmp_path)
    assert doc_claims.ignored_paths(root, ["../x", "state/a.log"]) >= {"state/a.log"}


def test_a_symlinked_dir_claim_does_not_drop_the_other_ignores(tmp_path):
    """A worktree with a linked .venv: git exits 128 ("beyond a symbolic link") for the whole batch. The other
    ignored claims must stay ignored; the erroring claim itself stays a miss (never silently ignored)."""
    root = _git_repo(tmp_path / "repo")
    target = tmp_path / "real-venv" / "bin"
    target.mkdir(parents=True)
    (root / ".venv").symlink_to(tmp_path / "real-venv")
    ignored = doc_claims.ignored_paths(root, [".venv/bin/python", "state/a.log", "config/x.env"])
    assert {"state/a.log", "config/x.env"} <= ignored
    assert ".venv/bin/python" not in ignored


def test_a_lone_erroring_claim_is_a_miss(tmp_path):
    root = _git_repo(tmp_path / "repo")
    (tmp_path / "elsewhere").mkdir()
    (root / "link").symlink_to(tmp_path / "elsewhere")
    assert doc_claims.ignored_paths(root, ["link/file.txt"]) == set()


def test_extract_paths():
    content = """
    `scripts/check.py` `README.md` `docs/guide/`
    `docs/<name>.md` `docs/$NAME.md` `docs/${NAME}.md` `docs/{name}.md`
    `docs/*.md` `docs/?.md` `docs/.../guide.md` `docs/…/guide.md`
    `review/local.md` `./review/local.md` `../review/local.md`
    `https://example.com/guide.md` `file:///tmp/guide.md`
    `--file=docs/guide.md` `cat docs/guide.md` `/tmp/guide.md` `~/guide.md`
    ``docs/ignored.md`` `docs/kept.md`
    """
    claims = list(doc_claims.extract_claims("docs/guide.md", dedent(content)))
    assert claims == [
        doc_claims.Claim("docs/guide.md", 2, "path", "scripts/check.py"),
        doc_claims.Claim("docs/guide.md", 2, "path", "README.md"),
        doc_claims.Claim("docs/guide.md", 2, "path", "docs/guide/"),
        doc_claims.Claim("docs/guide.md", 8, "path", "docs/kept.md"),
    ]


def test_extract_recipes():
    content = """
    Run `just setup --force`, then `just missing <arg>`.
    Ignore `just -g other`, `just <recipe>`, and `just task-{name}`.
    ~~~sh
    just health && just test tests/test_doc_claims.py
    $ just doc-claims
    just -g remote
    ~~~
    Plain prose just continues here.
    """
    claims = list(doc_claims.extract_claims("README.md", dedent(content)))
    assert [(claim.line, claim.kind, claim.claim) for claim in claims] == [
        (2, "recipe", "setup"),
        (2, "recipe", "missing"),
        (5, "recipe", "health"),
        (5, "recipe", "test"),
        (6, "recipe", "doc-claims"),
    ]


def test_paths_and_recipe_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "local.md").touch()
    (tmp_path / "root-dir").mkdir()
    (tmp_path / "justfile").write_text(
        'settings := "host:port"\nknown *args:\n    @true\n', encoding="utf-8",
    )
    (docs / "guide.md").write_text(
        "`local.md` `root-dir/` `missing.md` `just known arg` `just settings`",
        encoding="utf-8",
    )
    for log in ("CHANGELOG.md", "HANDOFF.md"):
        (tmp_path / log).write_text("`not-scanned.md`", encoding="utf-8")

    total, misses = doc_claims.check(tmp_path)
    assert total == 5
    assert misses == [
        doc_claims.Claim("docs/guide.md", 1, "path", "missing.md"),
        doc_claims.Claim("docs/guide.md", 1, "recipe", "settings"),
    ]


def test_recipe_summary_is_authoritative(tmp_path, monkeypatch):
    def summary(command, **kwargs):
        assert command == ["just", "--summary"]
        assert kwargs["cwd"] == tmp_path
        return subprocess.CompletedProcess(command, 0, "two one\n")

    monkeypatch.setattr(doc_claims.subprocess, "run", summary)
    assert doc_claims.recipe_names(tmp_path) == {"one", "two"}


def test_json_and_baseline(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(doc_claims, "ROOT", tmp_path)
    monkeypatch.setenv("PATH", "")
    (tmp_path / "README.md").write_text("`missing.md`\n\n`missing.md`", encoding="utf-8")
    baseline = tmp_path / "baseline.txt"
    monkeypatch.setattr(sys, "argv", ["doc_claims.py", "--json", "--write-baseline", str(baseline)])
    assert doc_claims.main() == 1
    assert json.loads(capsys.readouterr().out) == [
        {"doc": "README.md", "line": line, "kind": "path", "claim": "missing.md"}
        for line in (1, 3)
    ]
    assert baseline.read_text(encoding="utf-8") == "README.md|path|missing.md|TODO\n"

    monkeypatch.setattr(sys, "argv", ["doc_claims.py", "--baseline", str(baseline)])
    assert doc_claims.main() == 0
    assert capsys.readouterr().out == ""


def test_real_repo_doc_claims():
    result = subprocess.run(
        [
            sys.executable, "scripts/doc_claims.py",
            "--baseline", "bench/doc-claims-baseline.txt",
        ],
        cwd=doc_claims.ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode in (0, 1), result.stderr
    assert not result.stdout, (
        f"New documentation claims:\n{result.stdout}"
        "Fix the doc or add a baseline line with a reason."
    )
