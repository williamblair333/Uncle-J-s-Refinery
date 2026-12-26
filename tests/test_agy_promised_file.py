"""A Gemini job that was asked for a file and didn't write it isn't done (incident 2026-11-29)."""
import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts" / "delegate"))
import brief_lint as bl  # noqa: E402

BRIEF = "Review app.py for bugs. Write your report to `review/app.md`."


@pytest.fixture
def server(monkeypatch):
    spec = importlib.util.spec_from_file_location("delegate_server_promised", REPO / "scripts/delegate/server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "LOG_PATH", None)
    monkeypatch.setattr(mod, "read_quota", lambda now=None: {})
    monkeypatch.setattr(mod, "_pace_off", lambda: True)
    monkeypatch.setattr(mod, "_refused", lambda cwd, prompt: None)
    return mod


@pytest.mark.parametrize("task", ["code", "review"])
def test_a_job_that_wrote_no_report_is_not_ok(server, tmp_path, task):
    out = server.run_agy(BRIEF, cwd=str(tmp_path), task=task,
                         ask=lambda prompt, **kw: {"ok": True, "response": "All good."})
    assert out["ok"] is False and out["error"] == "missing_output"
    assert out["missing"] == ["review/app.md"]
    assert out["response"] == "All good."  # kept, so the caller can still use it


def test_without_a_folder_the_current_one_is_checked(server, tmp_path, monkeypatch):
    # ask_agy passes cwd=None when the caller names no folder; a crash here would throw the reply away
    monkeypatch.chdir(tmp_path)
    out = server.run_agy(BRIEF, task="code", ask=lambda prompt, **kw: {"ok": True, "response": "All good."})
    assert out["missing"] == ["review/app.md"] and out["response"] == "All good."
    (tmp_path / "review").mkdir()
    (tmp_path / "review" / "app.md").write_text("no bugs")
    assert server.run_agy(BRIEF, task="code", ask=lambda prompt, **kw: {"ok": True, "response": "x"})["ok"] is True


def test_a_job_that_wrote_its_report_is_ok(server, tmp_path):
    def ask(prompt, **kw):
        (tmp_path / "review").mkdir()
        (tmp_path / "review" / "app.md").write_text("no bugs")
        return {"ok": True, "response": "Done."}
    assert server.run_agy(BRIEF, cwd=str(tmp_path), task="code", ask=ask)["ok"] is True


def test_a_failed_job_keeps_its_own_error(server, tmp_path):
    out = server.run_agy(BRIEF, cwd=str(tmp_path), task="code",
                         ask=lambda prompt, **kw: {"ok": False, "error": "timeout"})
    assert out["error"] == "timeout"


@pytest.mark.parametrize("brief,missing", [
    ("Write ONE file: docs/a.md. Edit nothing else.", ["docs/a.md"]),
    ("Read x.py, then write tests/test_x.py and out.json.", ["tests/test_x.py"]),
    ("- Save the table to works/n.tsv and touch nothing else.", ["works/n.tsv"]),
    ("Do not write review/a.md.", []),
    ("The script must write state.json at the end.", []),
    ("Write the script with vim (show the body from solution.md).", []),
    ("Create local bare repos matching bill/repo.git first.", []),
    ("Write one file per chapter, reads/NN-name-2026.md.", []),
    ("```content\nWrite a.md today.\n```", []),
    ("Reply with the list. Write nothing.", []),
])
def test_which_files_count_as_promised(brief, missing, tmp_path):
    assert bl.missing_outputs(brief, str(tmp_path)) == missing
