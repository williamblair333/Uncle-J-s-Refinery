import json
import re
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from unittest.mock import Mock

import pytest

from scripts.qf_approver import approve, service, telegram

TOKEN = "123:fake-bot-token"
CHAT = 42
NOW = 1000
REQUEST = dict(op="request", action="send", figure="private-figure", invention=True,
               item_sha256="a" * 64, dest="gallery", cost_usd=1.25, wrapper="test")


def update(code, command="approve", *, chat=CHAT, sender=CHAT, kind="private", date=NOW):
    return {"message": {"chat": {"id": chat, "type": kind}, "from": {"id": sender},
                        "date": date, "text": f"/{command} {code}"}}


def test_figure_guard(monkeypatch):
    channel = telegram.Channel(TOKEN, CHAT, wait_seconds=0)
    channel.ready.set()
    send = Mock()
    monkeypatch.setattr(channel, "_post", send)
    request = REQUEST | {"figure": "gallery"}
    with pytest.raises(ValueError):
        channel.ask(request)
    assert service.decide(request, 0, channel) == ("denied", "approval channel error")
    send.assert_not_called()
    assert not channel.pending


def test_replay(monkeypatch):
    channel = telegram.Channel(TOKEN, CHAT, wait_seconds=0, clock=lambda: NOW)
    channel.ready.set()
    codes = []
    monkeypatch.setattr(telegram.secrets, "token_hex", Mock(side_effect=["111111", "222222"]))

    def send(method, chat_id, text):
        assert REQUEST["figure"] not in text
        assert text.endswith("\nlog seq 7 head 123456abcdef")
        codes.append(text.split()[1])
        channel.handle(update(codes[0]))

    monkeypatch.setattr(channel, "_post", send)
    assert channel.ask(REQUEST, 7, "123456abcdef") == "approved"
    assert channel.ask(REQUEST, 7, "123456abcdef") == "denied"
    assert codes == ["aaaaaaaaaaaa-111111", "aaaaaaaaaaaa-222222"]
    assert not channel.pending


def test_error_redaction(monkeypatch, capsys):
    channel = telegram.Channel(TOKEN, CHAT)
    channel.ready.set()
    monkeypatch.setattr(telegram, "urlopen", Mock(side_effect=OSError("failed " + TOKEN)))
    with pytest.raises(OSError) as error:
        channel.ask(REQUEST)
    assert TOKEN not in str(error.value)
    assert service.decide(REQUEST, 0, channel) == ("denied", "approval channel error")
    assert TOKEN not in capsys.readouterr().err
    assert not channel.pending


def test_no_channel(tmp_path):
    assert telegram.Channel.from_dir(tmp_path) is None
    assert service.decide(REQUEST, 0) == ("denied", "no approval channel yet")


class Bot(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # The default access log includes the token-bearing path.

    def do_POST(self):
        api = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == f"/bot{TOKEN}/sendMessage":
            api.messages.append(body)
            api.sent.put(body)
            if api.fail:
                self.send_error(500, TOKEN)
                return
            result = {}
        elif self.path == f"/bot{TOKEN}/getUpdates":
            api.polls.put(body)
            if body["offset"] == -1:
                result = [api.backlog]
            else:
                try:
                    item = api.updates.get(timeout=0.05)
                    result = [item] if item["update_id"] >= body["offset"] else []
                except Empty:
                    result = []
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(ok=True, result=result)).encode())


class Api(ThreadingHTTPServer):
    daemon_threads = False      # closing it waits for its threads: one that still wrote as Python ended crashed the run


@pytest.fixture
def bot(tmp_path):
    try:
        api = Api(("127.0.0.1", 0), Bot)
    except PermissionError:
        pytest.skip("loopback bind prohibited by sandbox")
    with api, service.open_server(tmp_path / "s", tmp_path / "state") as server:
        api.messages = []
        api.sent, api.updates, api.polls = Queue(), Queue(), Queue()
        api.fail = False
        api.backlog = dict(update("aaaaaaaaaaaa-abcdef"), update_id=90)
        api.address = server.server_address
        api.log = server.path
        channel = telegram.Channel(TOKEN, CHAT, f"http://127.0.0.1:{api.server_port}",
                                   wait_seconds=2, clock=lambda: NOW)
        server.channel = channel
        threads = [Thread(target=s.serve_forever, args=(0.01,)) for s in (api, server)]
        for thread in threads:
            thread.start()
        try:
            channel.start()
            assert channel.ready.wait(5), "backlog skip never finished"
            with ThreadPoolExecutor(2) as pool:
                api.submit = lambda: pool.submit(call, api)
                yield api
        finally:
            channel.close()
            if hasattr(channel, "_thread"):
                channel._thread.join(2)
            server.shutdown()
            api.shutdown()
            for thread in threads:
                thread.join()
        assert all(REQUEST["figure"] not in m["text"] for m in api.messages)


def call(api, request=REQUEST):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(5)
        client.connect(api.address)
        client.sendall(json.dumps(request).encode() + b"\n")
        with client.makefile("rb") as stream:
            return json.loads(stream.readline())


def code_sent(bot):
    body = bot.sent.get(timeout=3)
    code = body["text"].split()[1]
    assert re.fullmatch("a{12}-[0-9a-f]{6}", code)
    before = service.log.verify(bot.log)
    assert body == dict(chat_id=CHAT, text=(
        f"send {code} -> gallery, $1.25. /approve {code} or /deny {code}\n"
        f"log seq {before['last_seq']} head {before['head_sha256'][:12]}"))
    return code


def test_approve_and_show(bot):
    future = bot.submit()
    code = code_sent(bot)
    query = dict(op="show", code=code)
    assert call(bot, query) == dict(ok=True, pending={k: v for k, v in REQUEST.items() if k != "op"})
    unknown = dict(ok=False, error="unknown code")
    for bad in (None, [], code + "\n", "bad"):
        assert call(bot, dict(op="show", code=bad)) == unknown
    cmd = [sys.executable, approve.__file__, "show", code, "--socket", bot.address]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        f"{k}: {REQUEST[k]}" for k in ("figure", "action", "dest", "cost_usd", "item_sha256")]
    assert not bot.log.read_bytes()
    bot.updates.put(dict(update(code, date=NOW - 5), update_id=91))
    reply = future.result(timeout=4)
    assert reply["decision"] == "approved" and reply["reason"] == "approved by human"
    assert call(bot, query) == unknown
    assert subprocess.run(cmd, capture_output=True, timeout=5).returncode == 1
    assert json.loads(bot.log.read_bytes())["decision"] == "approved"


@pytest.mark.parametrize("changes", [
    {"command": "deny"}, {"chat": 7}, {"sender": 7}, {"kind": "group"},
    {"date": NOW - 6}, {"date": NOW + 3}, {"command": "approve "},
])
def test_denied(bot, changes):
    future = bot.submit()
    bot.updates.put(dict(update(code_sent(bot), **changes), update_id=91))
    reply = future.result(timeout=4)
    assert reply["decision"] == "denied" and reply["reason"] == "not approved"


def test_backlog_skipped(bot):
    assert bot.polls.get(timeout=2) == dict(offset=-1, timeout=0)
    assert bot.polls.get(timeout=2) == dict(offset=91, timeout=25)


def test_concurrent(bot):
    first = bot.submit()
    one = code_sent(bot)
    second = bot.submit()
    two = code_sent(bot)
    assert one != two
    bot.updates.put(dict(update(two, date=NOW + 2), update_id=91))
    bot.updates.put(dict(update(one, "deny"), update_id=92))
    assert second.result(timeout=4)["decision"] == "approved"
    assert first.result(timeout=4)["decision"] == "denied"
    assert service.log.verify(bot.log)["last_seq"] == 2


def test_http_error(bot, capsys):
    bot.fail = True
    reply = call(bot)
    assert reply["decision"] == "denied" and reply["reason"] == "approval channel error"
    assert TOKEN not in json.dumps(reply) + capsys.readouterr().err + bot.log.read_text()


def test_guard_no_message(bot):
    reply = call(bot, REQUEST | {"figure": "gallery"})
    assert reply["decision"] == "denied" and reply["reason"] == "approval channel error"
    assert bot.messages == []


def test_start_survives_telegram_down_then_heals(monkeypatch):
    # Must self-heal: Telegram unreachable at boot must not stop the service; requests are denied until the
    # backlog skip gets through, then the channel works.
    channel = telegram.Channel(TOKEN, CHAT, wait_seconds=0)
    calls = []

    def post(method, **body):
        calls.append(method)
        if len(calls) < 3:
            raise OSError("Telegram API request failed")
        return []

    monkeypatch.setattr(channel, "_post", post)
    monkeypatch.setattr(channel._stop, "wait", lambda seconds: False)  # no real sleep between retries
    channel.start()  # must not raise
    assert channel.ready.wait(5)
    channel.close()
    assert calls[:3] == ["getUpdates"] * 3


def test_not_ready_denies():
    channel = telegram.Channel(TOKEN, CHAT, wait_seconds=0)
    assert service.decide(REQUEST, 0, channel) == ("denied", "approval channel error")


@pytest.mark.parametrize("token, chat", [("t", "not-a-number"), ("", "5"), ("t", "")])
def test_bad_channel_files_mean_no_channel(tmp_path, token, chat):
    (tmp_path / "bot-token").write_text(token)
    (tmp_path / "chat-id").write_text(chat)
    assert telegram.Channel.from_dir(tmp_path) is None


def test_unreadable_token_means_no_channel(tmp_path, capsys):
    (tmp_path / "bot-token").mkdir()  # reading a directory raises an OSError other than FileNotFoundError
    (tmp_path / "chat-id").write_text("5")
    assert telegram.Channel.from_dir(tmp_path) is None
    assert "no approval channel" in capsys.readouterr().err


def test_handle_filters_and_first_reply(monkeypatch):
    channel = telegram.Channel(TOKEN, CHAT, wait_seconds=1, clock=lambda: NOW)
    channel.ready.set()

    def send(method, chat_id, text):
        assert REQUEST["figure"] not in text
        code = text.split()[1]
        snapshot = channel.show(code)
        snapshot.clear()
        assert channel.show(code) == REQUEST
        for invalid in (None, {}, {"message": None}, update(code, chat=7),
                        update(code, sender=7), update(code, kind="group"),
                        update(code, date=NOW - 6), update(code, date=NOW + 2),
                        update(code + "\n"), update(code, command="approve ")):
            channel.handle(invalid)
        channel.handle(update(code, "deny", date=NOW + 1))
        channel.handle(update(code))
        assert channel.pending[code]["result"] == "deny"

    monkeypatch.setattr(channel, "_post", send)
    assert channel.ask(REQUEST) == "denied"
    assert not channel.pending


def test_replay_over_socket(bot):
    first = bot.submit()
    old = code_sent(bot)
    bot.updates.put(dict(update(old), update_id=91))
    assert first.result(timeout=4)["decision"] == "approved"

    second = bot.submit()
    new = code_sent(bot)
    assert new != old
    bot.updates.put(dict(update(old), update_id=92))
    bot.updates.put(dict(update(new, "deny"), update_id=93))
    assert second.result(timeout=4)["decision"] == "denied"


STOP_ME = """
import sys, time
from scripts.qf_approver import service, telegram
telegram.Channel.__init__.__defaults__ = (sys.argv.pop(1), 900, time.time)
service.main()
"""


def test_stop_denies_and_logs_what_is_waiting(tmp_path):
    """The real service with a request waiting for 15 minutes: systemd's stop signal ends it at once, and the log says so."""
    try:
        api = Api(("127.0.0.1", 0), Bot)
    except PermissionError:
        pytest.skip("loopback bind prohibited by sandbox")
    api.messages, api.fail = [], False
    api.sent, api.updates, api.polls = Queue(), Queue(), Queue()
    api.backlog = dict(update("aaaaaaaaaaaa-abcdef"), update_id=90)
    api.address = str(tmp_path / "s")
    (tmp_path / "bot-token").write_text(TOKEN)
    (tmp_path / "chat-id").write_text(str(CHAT))
    thread = Thread(target=api.serve_forever, args=(0.01,))
    thread.start()
    running = subprocess.Popen(
        [sys.executable, "-c", STOP_ME, f"http://127.0.0.1:{api.server_port}", "--socket", api.address,
         "--state-dir", str(tmp_path / "state"), "--approval-dir", str(tmp_path)],
        cwd=Path(__file__).parents[1], stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(2):      # the second poll comes after the backlog is skipped, so the channel is ready
            api.polls.get(timeout=10)
        with ThreadPoolExecutor(1) as pool:
            reply = pool.submit(call, api)
            api.sent.get(timeout=5)
            # A stop in the instant of the connection closes it unanswered; client.py takes that as not approved.
            time.sleep(0.3)
            running.send_signal(signal.SIGTERM)
            running.wait(timeout=5)
            assert reply.result(timeout=5)["decision"] == "denied"
        assert running.returncode == 0
        record = json.loads((tmp_path / "state/actions.log").read_text())
        assert (record["decision"], record["reason"]) == ("denied", "not approved")
    finally:
        running.kill()
        running.communicate()
        api.shutdown()
        api.server_close()
        thread.join()


def test_closed_channel_takes_no_new_request(monkeypatch):
    channel = telegram.Channel(TOKEN, CHAT, wait_seconds=0)
    channel.ready.set()
    monkeypatch.setattr(channel, "_post", Mock())
    channel.close()
    assert service.decide(REQUEST, 0, channel) == ("denied", "approval channel error")
    channel._post.assert_not_called()
