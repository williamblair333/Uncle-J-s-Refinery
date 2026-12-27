"""ask_heretic(files=...): file text joins the prompt; bad paths are refused before any model call."""
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def d(monkeypatch):
    spec = importlib.util.spec_from_file_location("delegate_server_files", REPO / "scripts/delegate/server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.sent = []
    monkeypatch.setattr(mod, "_heretic_raw",
                        lambda prompt, *a, **k: mod.sent.append(prompt) or {"ok": True, "text": "x"})
    monkeypatch.setattr(mod, "_log", lambda *a, **k: None)
    return mod


def test_files_join_the_prompt_in_order(d, tmp_path):
    a, b = tmp_path / "a.md", tmp_path / "b.md"
    a.write_text("ALPHA")
    b.write_text("BETA")
    assert d.run_heretic("compare", files=[str(a), str(b)])["ok"]
    sent = d.sent[0]
    assert sent.index(str(a)) < sent.index("ALPHA") < sent.index(str(b)) < sent.index("BETA")
    assert sent.endswith("compare")


def test_no_files_leaves_the_prompt_alone(d):
    d.run_heretic("hi")
    assert d.sent == ["hi"]


def refused(d, files, error):
    out = d.run_heretic("hi", files=files)
    assert out["ok"] is False and out["error"].startswith(error), out
    assert d.sent == []


def test_relative_path_refused(d):
    refused(d, ["README.md"], "path_not_absolute")


def test_missing_file_refused(d, tmp_path):
    refused(d, [str(tmp_path / "nope")], "file_not_found")


def test_credential_file_refused_even_through_a_link(d, tmp_path):
    key = tmp_path / "id.pem"
    key.write_text("k")
    link = tmp_path / "notes.md"
    link.symlink_to(key)
    refused(d, [str(link)], "path_refused")


@pytest.mark.parametrize("name", [".env", ".env.local", "prod.env", "PROD.ENV", "prod.env.bak-20260101",
                                  ".service-token", ".service-token.bak-20260101"])
def test_credential_names_refused(d, tmp_path, name):
    (tmp_path / name).write_text("made up")
    refused(d, [str(tmp_path / name)], "path_refused")


@pytest.mark.parametrize("name", ["prod.env.example", "collect_token_cost.py", "token-budget.md",
                                  "environment.md", "env.py"])
def test_ordinary_names_still_read(d, tmp_path, name):
    (tmp_path / name).write_text("made up")
    assert d.run_heretic("hi", files=[str(tmp_path / name)])["ok"]


def test_total_size_is_capped_across_files(d, tmp_path):
    limit = d.ask_local_mod().MAX_INPUT_BYTES
    paths = []
    for n in "ab":
        p = tmp_path / n
        p.write_text("x" * (limit // 2 + 1))
        paths.append(str(p))
    refused(d, paths, "input_too_large")


def test_too_long_prompt_is_not_called_unreachable(monkeypatch):
    spec = importlib.util.spec_from_file_location("delegate_server_400", REPO / "scripts/delegate/server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class Chat:
        @staticmethod
        def ask_heretic(messages, think=False):
            return {"ok": False, "error": "heretic unreachable: HTTP Error 400: Bad Request"}
    monkeypatch.setattr(mod, "local_chat", lambda: Chat)
    out = mod._heretic_raw("x")
    assert "too long" in out["error"] and "unreachable" not in out["error"]
    assert "start it" not in out.get("hint", "")


@pytest.mark.parametrize("task,label", [("lookup", "lookup"), (None, None), ("the patient said", None)])
def test_the_kind_of_work_is_logged_but_never_free_text(d, monkeypatch, tmp_path, task, label):
    monkeypatch.undo()
    monkeypatch.setattr(d, "_heretic_raw", lambda *a, **k: {"ok": True, "text": "x"})
    monkeypatch.setattr(d, "LOG_PATH", tmp_path / "log.jsonl")
    d.run_heretic("hi", task=task)
    assert json.loads((tmp_path / "log.jsonl").read_text())["task"] == label


def test_every_kind_the_planner_uses_can_be_logged(d):
    from scripts import delegate_plan
    assert set(delegate_plan.KINDS) <= d._TASK_LABELS
