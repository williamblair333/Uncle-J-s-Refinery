"""scripts/local-claude/proxy.py: fold mid-conversation system messages, keep the system prefix."""
import importlib.util
import json
import subprocess

import pytest
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("lc_proxy", ROOT / "scripts" / "local-claude" / "proxy.py")
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)

SYSTEM = [{"type": "text", "text": "You are Claude Code."}, {"type": "text", "text": "env"}]


def test_no_system_messages_is_untouched():
    d = {"system": SYSTEM, "messages": [{"role": "user", "content": "hi"}]}
    out, moved = proxy.fix_request(d)
    assert moved == 0 and out is d


def test_system_after_user_folds_into_that_user_turn():
    d = {"system": SYSTEM, "messages": [
        {"role": "user", "content": "run cat"},
        {"role": "system", "content": "SessionStart hook context"},
    ]}
    out, moved = proxy.fix_request(d)
    assert moved == 1
    assert [m["role"] for m in out["messages"]] == ["user"]
    texts = [b["text"] for b in out["messages"][0]["content"]]
    assert texts[0] == "run cat"
    assert texts[1] == "<system-reminder>\nSessionStart hook context\n</system-reminder>"


def test_system_prompt_is_left_byte_identical():
    # appending to the system prompt kills llama-server's prefix cache
    d = {"system": SYSTEM, "messages": [{"role": "user", "content": "a"}, {"role": "system", "content": "b"}]}
    out, _ = proxy.fix_request(d)
    assert out["system"] == SYSTEM


def test_leading_system_message_becomes_a_user_turn_and_merges_with_the_next():
    d = {"messages": [
        {"role": "system", "content": [{"type": "text", "text": "deferred tools"}]},
        {"role": "user", "content": [{"type": "text", "text": "go"}]},
    ]}
    out, moved = proxy.fix_request(d)
    assert moved == 1
    assert [m["role"] for m in out["messages"]] == ["user"]
    assert [b["text"] for b in out["messages"][0]["content"]] == [
        "<system-reminder>\ndeferred tools\n</system-reminder>", "go"]


def test_system_after_assistant_starts_a_user_turn_that_absorbs_the_tool_result():
    d = {"messages": [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]},
        {"role": "system", "content": "reminder"},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]},
    ]}
    out, moved = proxy.fix_request(d)
    assert moved == 1
    roles = [m["role"] for m in out["messages"]]
    assert roles == ["user", "assistant", "user"]
    types = [b["type"] for b in out["messages"][2]["content"]]
    assert types == ["tool_result", "text"]  # tool_result must lead the turn after tool_use


@pytest.mark.parametrize("d", [{"messages": None}, {"messages": "x"}, {"messages": [1, 2]}, {}])
def test_malformed_messages_pass_through(d):
    # Codex review 2026-11-30: {"messages": null} raised TypeError and dropped the connection
    assert proxy.fix_request(d) == (d, 0)


def test_tool_reference_parts_become_text():
    # 12-15 parity: ToolSearch results carry tool_reference parts; Qwen4's template 500s on them
    ref = {"type": "tool_reference", "tool_name": "mcp__jcodemunch__search_symbols"}
    d = {"messages": [
        {"role": "user", "content": "find it"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "ToolSearch", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [ref]}]},
    ]}
    out, moved = proxy.fix_request(d)
    assert moved == 0
    part = out["messages"][2]["content"][0]["content"][0]
    assert part == {"type": "text", "text": "Tool loaded: mcp__jcodemunch__search_symbols"}
    assert "tool_reference" not in json.dumps(out)
    assert d["messages"][2]["content"][0]["content"][0] is ref  # input left alone


def test_tool_result_without_content_is_untouched():
    # agy review 12-15: the rewrite must not add "content": None and copy an unchanged request
    d = {"messages": [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1"}]}]}
    out, moved = proxy.fix_request(d)
    assert (out, moved) == (d, 0) and out is d


def test_forwarded_body_has_no_tool_reference(tmp_path, monkeypatch):
    # agy review 12-15: do_POST re-encoded only when system turns moved, so a request with
    # tool_reference parts and no system turn still reached llama-server unchanged (500)
    import http.server
    import threading
    import urllib.request
    monkeypatch.setattr(proxy, "LOG", tmp_path / "log.jsonl")
    seen = []

    class Upstream(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(self.rfile.read(int(self.headers["content-length"])))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    handler = proxy.make_handler(f"http://127.0.0.1:{up.server_port}")
    handler.log_message = lambda *a: None
    px = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    for s in (up, px):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        req = {"messages": [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
               "content": [{"type": "tool_reference", "tool_name": "Read"}]}]}]}
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{px.server_port}/v1/messages", data=json.dumps(req).encode(),
            headers={"Content-Type": "application/json"}), timeout=10).read()
    finally:
        up.shutdown()
        px.shutdown()
    assert seen and b"tool_reference" not in seen[0] and b"Tool loaded: Read" in seen[0]


def test_roles_alternate_after_fix():
    d = {"messages": [
        {"role": "user", "content": "1"}, {"role": "system", "content": "s1"},
        {"role": "system", "content": "s2"}, {"role": "user", "content": "2"},
        {"role": "assistant", "content": "a"}, {"role": "system", "content": "s3"},
    ]}
    out, moved = proxy.fix_request(d)
    assert moved == 3
    roles = [m["role"] for m in out["messages"]]
    assert all(a != b for a, b in zip(roles, roles[1:])), roles


def _serve(handler_cls):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_proxy_forwards_fixed_body_and_streams_reply(tmp_path, monkeypatch):
    seen = {}

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"] = self.path
            seen["body"] = json.loads(self.rfile.read(int(self.headers["content-length"])))
            body = b'event: message_stop\ndata: {}\n\n'
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    monkeypatch.setattr(proxy, "LOG", tmp_path / "lc.jsonl")
    up = _serve(Upstream)
    px = _serve(proxy.make_handler(f"http://127.0.0.1:{up.server_address[1]}"))
    req = urllib.request.Request(
        f"http://127.0.0.1:{px.server_address[1]}/v1/messages?beta=true",
        data=json.dumps({"system": SYSTEM, "messages": [
            {"role": "user", "content": "x"}, {"role": "system", "content": "y"}]}).encode(),
        headers={"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 200
        assert b"message_stop" in r.read()
    assert seen["path"] == "/v1/messages?beta=true"
    assert [m["role"] for m in seen["body"]["messages"]] == ["user"]
    log = tmp_path / "lc.jsonl"
    for _ in range(100):  # the proxy logs after the reply's last chunk, so wait for it
        if log.exists() and log.read_text().strip():
            break
        time.sleep(0.02)
    rec = json.loads(log.read_text().splitlines()[-1])
    assert rec["moved_system"] == 1 and rec["status"] == 200
    up.shutdown(); px.shutdown()


def test_proxy_reports_unreachable_upstream_as_502(tmp_path, monkeypatch):
    monkeypatch.setattr(proxy, "LOG", tmp_path / "lc.jsonl")
    px = _serve(proxy.make_handler("http://127.0.0.1:9"))  # discard port: nothing listens
    req = urllib.request.Request(f"http://127.0.0.1:{px.server_address[1]}/v1/messages",
                                 data=b'{"messages": []}', method="POST")
    try:
        urllib.request.urlopen(req, timeout=10)
        raise AssertionError("expected HTTPError")
    except urllib.error.HTTPError as e:
        assert e.code == 502
        assert b"unreachable" in e.read()
    px.shutdown()


def test_parse_result_skips_hook_output_and_reads_result_object():
    text = ('hook said hi\n{"partial": true\n'
            '{"total_cost_usd":0,"is_error":false,"num_turns":2,"result":"PONG",'
            '"type":"result","duration_ms":97239}\n')
    assert proxy.parse_result(text) == (True, "PONG (97 s, 2 turns)")


def test_parse_result_reports_error_and_missing_result():
    err = '{"is_error":true,"result":"Prompt is too long","type":"result","duration_ms":725,"num_turns":1}'
    ok, summary = proxy.parse_result(err)
    assert not ok and "Prompt is too long" in summary
    assert proxy.parse_result("") == (False, "no result object in claude output")


@pytest.mark.parametrize("result,ok", [
    ("PONG (12 s, 1 turns)", True), ("**PONG** (12 s, 1 turns)", True), ('"PONG." (3 s, 1 turns)', True),
    ("I cannot say PONG (3 s, 1 turns)", False), ("PONGO (3 s, 1 turns)", False),
])
def test_check_accepts_only_the_answer_itself(result, ok):
    # the regex local-claude.sh's `check` applies to parse_result's summary (Codex review 2026-11-30)
    src = (ROOT / "scripts" / "local-claude.sh").read_text()
    pattern = src.split('[[ "$result" =~ ', 1)[1].split(" ]]", 1)[0]
    r = subprocess.run(["bash", "-c", f'result="$1"; [[ "$result" =~ {pattern} ]]', "_", result])
    assert (r.returncode == 0) is ok


def test_health_endpoint():
    px = _serve(proxy.make_handler("http://127.0.0.1:9"))
    with urllib.request.urlopen(f"http://127.0.0.1:{px.server_address[1]}/local-claude/health", timeout=5) as r:
        assert json.loads(r.read())["ok"] is True
    px.shutdown()
