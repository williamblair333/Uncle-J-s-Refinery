"""ask_heretic's hint when Heretic is unreachable: name an open freeplay session, don't say "start it".

2026-12-09: a session got "start it from the chat page (:8091)" while freeplay had stopped Heretic
on purpose (and heretic.sh refuses to start it during a game).
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).parent.parent


def load():
    spec = importlib.util.spec_from_file_location(
        "delegate_server_hint", REPO / "scripts/delegate/server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fake_local_chat(game_open):
    return SimpleNamespace(
        ask_heretic=lambda messages, think=False: {
            "ok": False, "error": "heretic unreachable: <urlopen error [Errno 111] Connection refused>"},
        render_gpu=SimpleNamespace(game_session_open=lambda: game_open),
    )


def test_hint_names_open_game_session(monkeypatch):
    d = load()
    monkeypatch.setattr(d, "local_chat", lambda: _fake_local_chat(True))
    out = d._heretic_raw("hi")
    assert "freeplay" in out["hint"]
    assert ":8091" not in out["hint"]


def test_hint_says_start_it_without_a_game_session(monkeypatch):
    d = load()
    monkeypatch.setattr(d, "local_chat", lambda: _fake_local_chat(False))
    assert ":8091" in d._heretic_raw("hi")["hint"]


def test_hint_survives_a_broken_freeplay_check(monkeypatch):
    d = load()

    def boom():
        raise OSError("freeplay broke")

    fake = _fake_local_chat(False)
    fake.render_gpu.game_session_open = boom
    monkeypatch.setattr(d, "local_chat", lambda: fake)
    assert ":8091" in d._heretic_raw("hi")["hint"]
