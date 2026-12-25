"""End to end: the real telegram-gateway-poll.sh against a fake Telegram on 127.0.0.1.

Real bash, real curl, real urllib and real HTTP status codes. Only the host is swapped:
a `curl` wrapper on PATH rewrites the -K config's https://api.telegram.org URL to the
local server and execs the real curl; a sitecustomize rewrites the same prefix for
urllib requests (urlopen itself, and the script's no-redirect opener, are untouched).
claude is the fixture stub from tests/test_work_spool.py. (q125/q126, 2026-12-17)
"""
import http.server
import json
import os
import shlex
import shutil
import threading
import time
from pathlib import Path

import pytest

from tests.test_work_spool import executable, run, setup  # noqa: F401  (setup is a fixture)

REAL_CURL = shutil.which("curl")
pytestmark = pytest.mark.skipif(REAL_CURL is None, reason="curl not installed")
TOKEN = "123456:testTOKEN_abc"
REAL_API = "https://api.telegram.org"


class FakeTelegram(http.server.ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.updates = []
        self.poll_status = 200
        self.requests = []  # (path, body dict)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {"raw": raw.decode("utf-8", "replace")}
        srv = self.server
        srv.requests.append((self.path, body))
        if self.path == f"/bot{TOKEN}/getUpdates":
            status = srv.poll_status
            payload = {"ok": True, "result": srv.updates}
            self.send_response(status)
            if status in (301, 302, 303, 307, 308):
                self.send_header("Location", f"{srv.base}/elsewhere")
        elif self.path == "/elsewhere":
            payload = {"ok": True, "result": srv.updates}
            self.send_response(200)
        else:
            payload = {"ok": True, "result": {}}
            self.send_response(200)
        data = json.dumps(payload).encode()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST


@pytest.fixture
def e2e(setup, tmp_path):  # noqa: F811
    root, _, _, env = setup
    server = FakeTelegram()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    rewrites = tmp_path / "rewrites.log"
    # curl: rewrite the URL in the -K config read from stdin, then run the real curl.
    executable(
        tmp_path / "bin" / "curl",
        "#!/bin/bash\n"
        "cfg=$(cat)\n"
        f"new=$(printf '%s' \"$cfg\" | sed 's|{REAL_API}|{server.base}|g')\n"
        f'[[ "$cfg" == "$new" ]] || echo curl >> {shlex.quote(str(rewrites))}\n'
        f'printf "%s\\n" "$new" | exec {shlex.quote(REAL_CURL)} "$@"\n',
    )
    # urllib: rewrite Request URLs; keep the real urlopen.
    (tmp_path / "sitecustomize.py").write_text(
        "import urllib.request\n"
        "_init = urllib.request.Request.__init__\n"
        "def _rewrite(self, url, *a, **k):\n"
        f"    if url.startswith({REAL_API!r}):\n"
        f"        url = {server.base!r} + url[len({REAL_API!r}):]\n"
        f"        open({str(rewrites)!r}, 'a').write('urllib\\n')\n"
        "    _init(self, url, *a, **k)\n"
        "urllib.request.Request.__init__ = _rewrite\n"
    )
    env.update(TELEGRAM_BOT_TOKEN=TOKEN, TELEGRAM_CHAT_ID="555",
               no_proxy="127.0.0.1", NO_PROXY="127.0.0.1")
    for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"):
        env.pop(key, None)
    env.pop("UJ_SECRETS_FILE", None)
    env["UJ_HEARTBEAT_DIR"] = str(tmp_path / "heartbeat")
    yield root, env, server, tmp_path
    server.shutdown()
    server.server_close()


def _update(uid, text):
    return {"update_id": uid, "message": {"message_id": uid, "chat": {"id": 555},
                                          "date": int(time.time()), "text": text}}


def _sends(server):
    return [body.get("text", "") for path, body in server.requests
            if path == f"/bot{TOKEN}/sendMessage"]


def _offset(root):
    path = root / "state/telegram-gateway-offset.txt"
    return path.read_text().strip() if path.exists() else None


def test_e2e_normal_message_gets_reply_and_offset_advances(e2e):
    root, env, server, tmp = e2e
    server.updates = [_update(100, "hello")]
    result = run(e2e_setup(e2e), "telegram-gateway-poll.sh")
    assert result.returncode == 0, result.stderr
    assert any("hello" in t and "goodbye" in t for t in _sends(server)), server.requests
    assert Path(env["CLAUDE_LOG"]).exists()
    assert _offset(root) == "101"
    assert not (tmp / "heartbeat").exists()     # no folder: the gateway works, nothing is written
    assert {"curl", "urllib"} <= set((tmp / "rewrites.log").read_text().split())


def test_e2e_empty_poll_leaves_a_heartbeat(e2e):
    root, _, _, tmp = e2e
    (tmp / "heartbeat").mkdir()
    assert run(e2e_setup(e2e), "telegram-gateway-poll.sh").returncode == 0
    assert [p.name for p in (tmp / "heartbeat").iterdir()] == ["telegram-gateway"]
    assert (tmp / "heartbeat/telegram-gateway").read_text() == "ok\n"
    (root / "state/disabled-features").write_text("uncle-j-telegram-gateway\n")
    assert run(e2e_setup(e2e), "telegram-gateway-poll.sh").returncode == 0
    assert (tmp / "heartbeat/telegram-gateway").read_text() == "off\n"


@pytest.mark.parametrize("minutes,polled", [(61, True), (5, False)])
def test_e2e_a_leftover_lock_does_not_stop_the_gateway_for_good(e2e, minutes, polled):
    root, _, server, _ = e2e
    lock = root / "state/telegram-gateway.lock.d"
    lock.mkdir()
    os.utime(lock, (time.time() - minutes * 60,) * 2)
    assert run(e2e_setup(e2e), "telegram-gateway-poll.sh").returncode == 0
    assert bool(server.requests) is polled
    assert lock.exists() is not polled


@pytest.mark.parametrize("status", [500, 302])
def test_e2e_getupdates_error_leaves_offset_unchanged(e2e, status):
    root, env, server, tmp = e2e
    (tmp / "heartbeat").mkdir()
    server.poll_status = status
    server.updates = [_update(100, "hello")]
    (root / "state/telegram-gateway-offset.txt").write_text("50\n")
    result = run(e2e_setup(e2e), "telegram-gateway-poll.sh")
    assert result.returncode == 0, result.stderr
    assert _offset(root) == "50"
    assert _sends(server) == []
    assert not Path(env["CLAUDE_LOG"]).exists()
    assert not any(path == "/elsewhere" for path, _ in server.requests)
    assert [p for p, _ in server.requests] == [f"/bot{TOKEN}/getUpdates"]
    assert not list((tmp / "heartbeat").iterdir())
    assert f"HTTP {status}" in (root / "state/telegram-gateway.log").read_text()


def test_e2e_work_without_work_root_is_refused_with_reply(e2e):
    root, env, server, _ = e2e
    env.pop("QF_TELEGRAM_WORK_ROOT", None)
    env.pop("TG_WORK_SPOOL_DIR", None)
    server.updates = [_update(200, "/work do something")]
    result = run(e2e_setup(e2e), "telegram-gateway-poll.sh")
    assert result.returncode == 0, result.stderr
    assert any("disabled" in t for t in _sends(server)), server.requests
    assert not Path(env["CLAUDE_LOG"]).exists()
    assert _offset(root) == "201"


def e2e_setup(e2e):
    root, env, _, _ = e2e
    return (root, None, None, env)
