"""local_chat: a clear error when Think first eats the token cap, and the date line."""
import importlib.util
import json
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SERVER = REPO / "scripts" / "local_chat" / "server.py"


def _load(monkeypatch):
    monkeypatch.setenv("CHAT_MAX_TOKENS", "1024")
    spec = importlib.util.spec_from_file_location("local_chat_server_think_date", SERVER)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.syspath_prepend(str(SERVER.parent))
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod.render_gpu, "busy", lambda: False)
    return mod


def _reply(monkeypatch, mod, message, finish):
    sent = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return json.dumps({"choices": [{"message": message, "finish_reason": finish}]}).encode()

    def fake_urlopen(req, timeout=None):
        sent["body"] = json.loads(req.data)
        return Resp()

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    return sent


def test_reasoning_ate_the_cap_says_so(monkeypatch):
    mod = _load(monkeypatch)
    _reply(monkeypatch, mod, {"content": "", "reasoning_content": "Let me think..."}, "length")
    out = mod._ask_heretic([{"role": "user", "content": "hi"}], think=True)
    assert not out["ok"]
    assert out["error"] == ("ran out of room while thinking (cap 1024 tokens): "
                            "untick Think first, or raise CHAT_MAX_TOKENS")


def test_empty_without_reasoning_keeps_old_message(monkeypatch):
    mod = _load(monkeypatch)
    _reply(monkeypatch, mod, {"content": ""}, "length")
    out = mod._ask_heretic([{"role": "user", "content": "hi"}])
    assert out == {"ok": False, "error": "empty answer (finish_reason length)"}


def test_empty_stop_with_reasoning_keeps_old_message(monkeypatch):
    mod = _load(monkeypatch)
    _reply(monkeypatch, mod, {"content": "", "reasoning_content": "x"}, "stop")
    out = mod._ask_heretic([{"role": "user", "content": "hi"}], think=True)
    assert out["error"] == "empty answer (finish_reason stop)"


def test_request_starts_with_date_line(monkeypatch):
    mod = _load(monkeypatch)
    sent = _reply(monkeypatch, mod, {"content": "ok"}, "stop")
    out = mod._ask_heretic([{"role": "user", "content": "what day is it?"}])
    assert out["ok"]
    msgs = sent["body"]["messages"]
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"].startswith("Current date and time: ")
    assert time.strftime("%Y-%m-%d") in msgs[0]["content"]
    assert msgs[1] == {"role": "user", "content": "what day is it?"}


def test_date_merges_into_existing_system_message(monkeypatch):
    mod = _load(monkeypatch)
    now = time.mktime((2026, 11, 3, 14, 5, 0, 0, 0, -1))
    msgs = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "hi"}]
    out = mod.with_date(msgs, now=now)
    assert len(out) == 2 and [m["role"] for m in out] == ["system", "user"]
    assert out[0]["content"].startswith("Current date and time: Tuesday 2026-11-03 14:05 ")
    assert out[0]["content"].endswith("\n\nBe brief.")
    assert msgs[0]["content"] == "Be brief."  # caller's list untouched


def test_chat_history_does_not_save_the_date_line(monkeypatch, tmp_path):
    mod = _load(monkeypatch)
    monkeypatch.setattr(mod, "CHATS", tmp_path)
    _reply(monkeypatch, mod, {"content": "ok"}, "stop")
    monkeypatch.setattr(mod, "BACKENDS", {**mod.BACKENDS, "heretic": mod._ask_heretic})
    out = mod.chat({"text": "hi"})
    assert out["ok"]
    saved = [json.loads(l) for l in (tmp_path / f"{out['chat_id']}.jsonl").read_text().splitlines()]
    assert [e["role"] for e in saved] == ["user", "assistant"]
