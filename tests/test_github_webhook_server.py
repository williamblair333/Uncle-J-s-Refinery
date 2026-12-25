"""The webhook server reads diffs strangers can write: its Claude call gets no tools, and only a real review is posted."""

import hashlib
import hmac
import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest

REPO = Path(__file__).resolve().parents[1]
PAYLOAD = {
    "action": "opened",
    "pull_request": {"number": 7, "title": "t", "user": {"login": "stranger"}},
    "repository": {"full_name": "o/r"},
}


@pytest.fixture
def server(tmp_path, monkeypatch):
    """Load a copy from a scratch root: the script reads .env and writes state/ next to itself."""
    script = tmp_path / "root" / "scripts" / "github-webhook-server.py"
    script.parent.mkdir(parents=True)
    shutil.copy(REPO / "scripts" / "github-webhook-server.py", script)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-key")
    spec = importlib.util.spec_from_file_location("github_webhook_server", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.comments, module.messages = [], []
    monkeypatch.setattr(module, "github_comment", lambda repo, number, body: module.comments.append(body))
    monkeypatch.setattr(module, "telegram_send", module.messages.append)
    monkeypatch.setattr(module, "fetch_pr_diff", lambda repo, number: "+ a line from the diff")
    return module


def _fake_claude(server, tmp_path, monkeypatch, body):
    calls = tmp_path / "call.json"
    fake = tmp_path / "claude"
    fake.write_text(f"""#!{sys.executable}
import json, os, sys
json.dump({{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "cwd": os.listdir(".")}}, open({str(calls)!r}, "w"))
{body}
""")
    fake.chmod(0o755)
    monkeypatch.setattr(server, "CLAUDE_BIN", str(fake))
    return calls


def test_the_review_call_has_no_tools_and_is_posted(server, tmp_path, monkeypatch):
    calls = _fake_claude(server, tmp_path, monkeypatch, "print('looks good')")
    server.handle_pull_request(PAYLOAD)
    call = json.loads(calls.read_text())
    assert call["argv"] == server.CLAUDE_TEXT_FLAGS
    assert call["argv"][call["argv"].index("--tools") + 1] == ""
    assert not any("skip-permissions" in a for a in call["argv"])
    assert "a line from the diff" in call["stdin"]
    assert call["cwd"] == []
    [comment] = server.comments
    assert "looks good" in comment


def test_the_flags_are_those_of_claude_text(server):
    text = (REPO / "scripts/lib/claude_text.sh").read_text()
    line = next(x for x in text.splitlines() if '"$bin" --print' in x)
    flags = line.split('"$bin" ', 1)[1].split(' "${model[@]}"', 1)[0]
    assert [f.strip('"') for f in flags.split()] == server.CLAUDE_TEXT_FLAGS


@pytest.mark.parametrize("body", [
    "print('half a review'); sys.exit(1)",
    "print('Not logged in <run /login>', file=sys.stderr); sys.exit(1)",
    "pass",
])
def test_a_failed_review_is_not_posted(server, tmp_path, monkeypatch, body):
    _fake_claude(server, tmp_path, monkeypatch, body)
    server.handle_pull_request(PAYLOAD)
    assert server.comments == []
    [message] = server.messages
    assert "was not reviewed" in message
    assert "<run" not in message  # Telegram refuses a message with a stray tag


def test_a_missing_claude_is_reported(server, monkeypatch):
    monkeypatch.setattr(server, "CLAUDE_BIN", "/nonexistent/claude")
    server.handle_pull_request(PAYLOAD)
    assert server.comments == []
    assert "no claude binary" in server.messages[0]


def test_signature(server, monkeypatch):
    good = "sha256=" + hmac.new(b"test-key", b"body", hashlib.sha256).hexdigest()
    assert server.verify_signature(b"body", good)
    assert not server.verify_signature(b"other", good)
    assert not server.verify_signature(b"body", "")
    monkeypatch.setattr(server, "WEBHOOK_SECRET", "")
    assert not server.verify_signature(b"body", good)
