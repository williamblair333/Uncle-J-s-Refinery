"""scripts/telegram_bots.py against a fake Telegram server: what each chore does, and that no token is ever printed."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]
OLD, NEW, OTHER, DEAD = "111:old-token_A", "111:new-token_B", "222:other-token_C", "111:dead-token"


@pytest.fixture
def tool():
    spec = importlib.util.spec_from_file_location("telegram_bots", ROOT / "scripts/telegram_bots.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def telegram(tool, monkeypatch):
    """Answers for tokens in `valid`; `calls` holds every method and its fields."""
    class Handler(BaseHTTPRequestHandler):
        valid, calls, answers = {OLD, NEW, OTHER}, [], {}

        def do_POST(self):
            _, token, method = self.path.split("/")
            fields = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.calls.append((method, fields))
            good = token.removeprefix("bot") in self.valid and self.answers.get(method, True) is not None
            result = self.answers.get(method) or {"username": f"bot{token[3:6]}", "pending_update_count": 0, "url": ""}
            # A refusal that repeats the token: the tool must still not print it.
            body = {"ok": True, "result": result} if good else {"ok": False, "description": f"Unauthorized {token[3:]}"}
            data = json.dumps(body).encode()
            self.send_response(200 if good else 401)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(tool, "API", f"http://127.0.0.1:{server.server_port}")
    yield Handler
    server.shutdown()
    server.server_close()


@pytest.fixture
def run(tool, tmp_path, capsys, monkeypatch):
    settings = tmp_path / "settings"
    settings.write_text(f'# mine\nexport T_TOKEN="{OLD}"\nT_CHAT=42\nLAST=1\n')
    settings.chmod(0o600)
    config = tmp_path / "bots.toml"
    config.write_text(f'[mine]\nfile = "{settings}"\ntoken_key = "T_TOKEN"\nchat_key = "T_CHAT"\nused_by = "a test"\n'
                      'after_new_token = ["restart it"]\n')
    monkeypatch.setattr(tool.sys.stdin, "isatty", lambda: True, raising=False)

    def go(*args, typed=None):
        monkeypatch.setattr(tool.getpass, "getpass", lambda prompt: typed)
        monkeypatch.setattr(tool.set_token, "__defaults__", (tool.getpass.getpass,))
        code = tool.main(list(args), [config])
        out = capsys.readouterr()
        assert not any(t.split(":")[1] in out.out + out.err for t in (OLD, NEW, OTHER, DEAD))
        return code, out.out + out.err
    go.settings, go.config = settings, config
    return go


def test_list_needs_no_network(run, tool, monkeypatch):
    monkeypatch.setattr(tool, "call", None)
    code, text = run("list")
    assert code == 0 and "mine: used by a test; T_TOKEN in" in text


def test_check_says_ok_or_names_what_is_wrong(run, telegram):
    code, text = run("check")
    assert code == 0 and "OK    mine: @bot111, chat reachable, 0 messages waiting" in text
    assert ("sendChatAction", {"chat_id": "42", "action": "typing"}) in telegram.calls
    telegram.answers["sendChatAction"] = None   # he blocked the bot
    assert run("check", "mine")[0] == 1
    telegram.valid = {OTHER}
    code, text = run("check")
    assert code == 1 and "FAIL  mine: Telegram refused getMe: 401" in text


def test_check_goes_on_after_a_bot_that_fails(run, telegram):
    run.config.write_text('[gone]\nfile = "/nonexistent/x"\ntoken_key = "A"\n' + run.config.read_text())
    code, text = run("check")
    assert code == 1 and "FAIL  gone" in text and "OK    mine" in text


def test_a_webhook_beside_a_poller_is_a_failure(run, telegram):
    telegram.answers["getWebhookInfo"] = {"url": "https://example.com", "pending_update_count": 3}
    assert run("check")[0] == 0
    run.config.write_text(run.config.read_text() + 'poller = "the gateway"\n')
    code, text = run("check")
    assert code == 1 and "the gateway gets no messages" in text


def test_chat_id_lists_who_wrote_and_takes_nothing_from_the_queue(run, telegram):
    telegram.answers["getUpdates"] = [{"update_id": 1, "message": {"chat": {"id": 7, "first_name": "Ann"}}},
                                      {"update_id": 2, "message": {"chat": {"id": -9, "title": "House"}}}]
    code, text = run("chat-id", "mine")
    assert code == 0 and text == "7  Ann\n-9  House\n"
    assert telegram.calls == [("getUpdates", {})]


def test_chat_id_keeps_away_from_a_bot_that_something_reads(run, telegram):
    run.config.write_text(run.config.read_text() + 'poller = "the gateway"\n')
    code, text = run("chat-id", "mine")
    assert code == 1 and "the gateway reads this bot" in text and not telegram.calls


def test_send(run, telegram):
    assert run("send", "mine", "it's", "me")[0] == 0
    assert telegram.calls == [("sendMessage", {"chat_id": "42", "text": "it's me"})]


def test_a_new_token_is_tried_then_written_and_the_rest_stays(run, telegram):
    code, text = run("set-token", "mine", typed=f" {NEW} ")
    assert code == 0 and "NEXT  restart it" in text
    assert telegram.calls == [("getMe", {})]
    assert run.settings.read_text() == f"# mine\nexport T_TOKEN={NEW}\nT_CHAT=42\nLAST=1\n"
    assert run.settings.stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in run.settings.parent.iterdir()) == ["bots.toml", "settings"]
    assert run("check")[0] == 0


@pytest.mark.parametrize("typed,says", [
    ("hello", "isn't a bot token"), (OLD, "already in use"), (OTHER, "another bot"), (DEAD, "refused getMe")])
def test_a_wrong_token_changes_nothing(run, telegram, typed, says):
    before = run.settings.read_bytes()
    code, text = run("set-token", "mine", typed=typed)
    assert code == 1 and says in text
    assert run.settings.read_bytes() == before


def test_set_token_refuses_a_file_others_can_read_and_a_missing_line(run, telegram):
    run.settings.chmod(0o644)
    assert "chmod 600" in run("set-token", "mine", typed=NEW)[1]
    run.settings.chmod(0o600)
    run.settings.write_text("T_CHAT=42\n")
    assert "no T_TOKEN line" in run("set-token", "mine", typed=NEW)[1]
    assert not telegram.calls


def test_set_token_needs_a_terminal(run, tool, telegram, monkeypatch):
    monkeypatch.setattr(tool.sys.stdin, "isatty", lambda: False, raising=False)
    assert "your own terminal" in run("set-token", "mine", typed=NEW)[1]


def test_no_answer_is_said_without_the_address(run, tool, monkeypatch):
    monkeypatch.setattr(tool, "API", "http://127.0.0.1:1")
    code, text = run("check")
    assert code == 1 and "no usable answer from Telegram for getMe" in text
    assert "127.0.0.1" not in text


@pytest.mark.parametrize("raw", [b"POST /bot%s/getMe HTTP/1.1\r\n\r\n" % OLD.encode(),
                                 b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nshort",
                                 b"HTTP/1.1 401 No\r\nContent-Length: 100\r\n\r\nshort"])
def test_a_broken_answer_is_a_failure_not_a_traceback(run, tool, monkeypatch, raw):
    import socket
    server = socket.create_server(("127.0.0.1", 0))

    def answer():
        connection, _ = server.accept()
        with connection:
            connection.recv(65536)
            connection.sendall(raw)
    threading.Thread(target=answer, daemon=True).start()
    monkeypatch.setattr(tool, "API", f"http://127.0.0.1:{server.getsockname()[1]}")
    with server:
        code, text = run("check")
    assert code == 1 and "FAIL  mine" in text


def test_messages_that_pile_up_are_a_failure(run, telegram):
    telegram.answers["getWebhookInfo"] = {"url": "", "pending_update_count": 50}
    assert run("check")[0] == 0   # nothing reads this bot, so they may wait
    telegram.answers["getWebhookInfo"] = {"url": "https://x", "pending_update_count": 50, "last_error_message": "refused"}
    code, text = run("check")
    assert code == 1 and "50 messages wait" in text and "refused" in text
    telegram.answers["getWebhookInfo"] = {"url": "", "pending_update_count": 50}
    run.config.write_text(run.config.read_text() + 'poller = "the gateway"\n')
    code, text = run("check")
    assert code == 1 and "50 messages wait" in text and "is the gateway running" in text


@pytest.mark.parametrize("line", [f'"{OLD}" # prod', f"{OLD}  # prod"])
def test_a_comment_after_the_token_does_not_hide_whose_it_is(run, telegram, line):
    run.settings.write_text(f"T_TOKEN={line}\nT_CHAT=42\n")
    assert run("check")[0] == 0
    assert "another bot" in run("set-token", "mine", typed=OTHER)[1]


def test_set_token_refuses_a_file_of_another_user(run, tool, telegram, monkeypatch):
    monkeypatch.setattr(tool.os, "geteuid", lambda: 12345)
    code, text = run("set-token", "mine", typed=NEW)
    assert code == 1 and "belongs to another user" in text and not telegram.calls


def test_a_mistake_in_the_list_of_bots_is_named(run):
    run.config.write_text('[x]\nfile = "a"\ntoken_key = "b"\ntokn = "c"\n')
    code, text = run("list")
    assert code == 1 and "[x] needs file and token_key" in text
    assert "no bot called" in run_known(run)


def run_known(run):
    run.config.write_text('[x]\nfile = "a"\ntoken_key = "b"\n')
    return run("check", "y")[1]


def test_the_shipped_list_loads(tool):
    assert "refinery" in tool.load_bots([ROOT / "config/telegram-bots.toml"])
