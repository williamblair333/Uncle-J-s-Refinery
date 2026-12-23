"""local_chat: CHAT_MAX_TOKENS / CHAT_TIMEOUT env knobs, defaults unchanged."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SERVER = REPO / "scripts" / "local_chat" / "server.py"


def _load(monkeypatch, **env):
    for k in ("CHAT_MAX_TOKENS", "CHAT_TIMEOUT", "SEARXNG_URL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location("local_chat_server_knobs", SERVER)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.syspath_prepend(str(SERVER.parent))
    spec.loader.exec_module(mod)
    return mod


def test_defaults_unchanged(monkeypatch):
    mod = _load(monkeypatch)
    assert mod.MAX_TOKENS == 8192 and mod.TIMEOUT == 600


def test_env_sets_cap_and_timeout_and_cap_reaches_request(monkeypatch):
    mod = _load(monkeypatch, CHAT_MAX_TOKENS="1024", CHAT_TIMEOUT="900")
    assert mod.MAX_TOKENS == 1024 and mod.TIMEOUT == 900
    sent = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return json.dumps({"choices": [{"message": {"content": "51"}}]}).encode()

    def fake_urlopen(req, timeout=None):
        sent["body"] = json.loads(req.data)
        sent["timeout"] = timeout
        return Resp()

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(mod.render_gpu, "busy", lambda: False)
    out = mod._ask_heretic([{"role": "user", "content": "17*3?"}])
    assert out["ok"] and out["text"] == "51"
    assert sent["body"]["max_tokens"] == 1024 and sent["timeout"] == 900


def test_bad_value_fails_at_start():
    env = {**os.environ, "CHAT_MAX_TOKENS": "lots"}
    p = subprocess.run([sys.executable, "-c", f"import runpy; runpy.run_path({str(SERVER)!r})"],
                       env=env, capture_output=True, text=True, cwd=SERVER.parent)
    assert p.returncode != 0 and "ValueError" in p.stderr


def test_search_goes_to_the_house_page_unless_overridden(monkeypatch):
    assert _load(monkeypatch).SEARX_URL == "https://search.home.arpa"
    assert _load(monkeypatch, SEARXNG_URL="http://127.0.0.1:8086/").SEARX_URL == "http://127.0.0.1:8086"
