"""render_check.py must never report success for a page it didn't check (seen 2026-12-24: Gitea 401, exit 0)."""
import importlib.util
import io
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "global-skills" / "writing-docs" / "render_check.py"
NOTE = "> [!NOTE]\n> hello\n"
NOTE_HTML = '<blockquote class="attention-header">hello</blockquote>'


@pytest.fixture
def run(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("render_check", SCRIPT)
    rc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rc)

    def go(text, origin="https://git.example/me/repo.git", gitea=None, github=None, args=()):
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        if origin:
            subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", origin], check=True)
        page = tmp_path / "README.md"
        page.write_text(text, encoding="utf-8")

        def fake(answer):
            def render(*_):
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return render

        monkeypatch.setattr(rc, "gitea_render", fake(gitea))
        monkeypatch.setattr(rc, "github_render", fake(github))
        monkeypatch.setattr(sys, "argv", ["render_check.py", str(page), "--out", str(tmp_path / "out"), *args])
        return rc.main()

    return go


def denied():
    return urllib.error.HTTPError("https://git.example", 401, "Unauthorized", {}, io.BytesIO())


def test_rendered_page_passes(run):
    assert run(NOTE, gitea=NOTE_HTML) == 0


def test_feature_that_does_not_render_fails(run, capsys):
    assert run(NOTE, gitea="<p>hello</p>") == 1
    assert "NOT rendered" in capsys.readouterr().out


def test_missing_image_fails(run):
    assert run("![x](img/none.png)\n", gitea="<p></p>") == 1


def test_refused_login_is_not_a_pass(run, capsys):
    assert run(NOTE, gitea=denied()) == 2
    out = capsys.readouterr().out
    assert "NOT CHECKED" in out and "login" in out


def test_one_failed_forge_is_not_hidden_by_the_other(run):
    assert run(NOTE, gitea=OSError("down"), github="<p></p>", args=["--github"]) == 2


def test_nothing_to_render_with_is_not_a_pass(run):
    assert run(NOTE, origin=None) == 2


def test_github_failure_is_not_a_pass(run):
    assert run(NOTE, origin="https://github.com/me/repo.git", github=RuntimeError("gh: not logged in")) == 2


def test_features_githubs_api_cannot_show_do_not_fail(run):
    assert run(NOTE, origin="https://github.com/me/repo.git", github="<p>hello</p>") == 0
