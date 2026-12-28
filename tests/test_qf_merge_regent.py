"""The merge bot with approvals signed by William's key: scripts/qf_merge/qf_merge.py and regent.py together."""

import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts.qf_merge import qf_merge as m
from tests.test_regent import Key, regent

REPO, HEAD, NOW = "bill/demo", "a" * 40, 1_800_000_000
FOLDER = Path(m.__file__).parent


def when(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class Bot:
    """One critical repo with one green PR, a clock, and a list of the messages William got."""

    def __init__(self, tmp_path, monkeypatch):
        self.state, self.key, self.now = tmp_path, Key(), NOW
        self.reviews, self.merged, self.sent, self.log = [], [], [], []
        self.pr = {"number": 1, "title": "a\nchange", "mergeable": True, "base": {"ref": "main"},
                   "html_url": "https://g/1", "head": {"sha": HEAD, "repo": {"full_name": REPO}}}
        (tmp_path / "regent.allowed_signers").write_text(self.key.line())
        monkeypatch.setattr(m, "STATE", tmp_path)
        monkeypatch.setattr(m, "http", self.http)
        monkeypatch.setattr(m, "telegram", lambda text: self.send(text))
        self.send = self.sent.append
        real = m.key_approvals

        def with_clock(log):
            keys = real(log)
            keys.clock = lambda: self.now
            return keys

        monkeypatch.setattr(m, "key_approvals", with_clock)

    def http(self, token, method, path, body=None):
        if method == "POST":
            self.merged.append(body["head_commit_id"])
            return 200, {}
        first = path.endswith("page=1")
        if "/reviews?" in path:
            return 200, self.reviews if first else []
        if "/pulls?" in path:
            return 200, [self.pr] if first else []
        if "/status?" in path:
            return 200, {"statuses": [{"id": 1, "context": "ci", "status": "success"}], "total_count": 1}
        if "/branches/" in path:
            return 200, {"protected": True}
        return (404, {}) if "/contents/" in path else (200, {"default_branch": "main"})

    def comment(self, body, login="agent-bot", state="COMMENT", **more):
        self.reviews.append({"id": len(self.reviews) + 1, "user": {"login": login}, "state": state, "body": body,
                             "commit_id": HEAD, "submitted_at": when(self.now), **more})

    def approve(self, flags=1, **changed):
        fields = {"repo": REPO, "pr": 1, "head": HEAD, "base": "main", "issued": self.now, "expires": self.now + 3600}
        text = regent.statement(**{**fields, **changed})
        self.comment(text + self.key.sign(text, flags))

    def run(self, later=0):
        """One pass, this many seconds later; what it logged."""
        self.now += later
        self.log.clear()
        assert m.run("t", [REPO], {}, self.log.append) == 0
        return " / ".join(self.log)


@pytest.fixture
def bot(tmp_path, monkeypatch):
    return Bot(tmp_path, monkeypatch)


def test_a_touch_merges_after_a_message_and_two_minutes(bot):
    bot.approve()
    assert "approved by key, waiting" in bot.run()
    assert "approved by key, waiting" in bot.run(119)
    assert not bot.merged and len(bot.sent) == 1
    assert "bill/demo#1, a change" in bot.sent[0] and HEAD[:12] in bot.sent[0] and "https://g/1/files" in bot.sent[0]
    assert "approved by key, signature " in bot.run(1)
    assert bot.merged == [HEAD] and len(bot.sent) == 1


def test_requesting_changes_during_the_wait_stops_it(bot):
    bot.approve()
    bot.run()
    bot.now += 30
    bot.comment("wrong one", login="bill", state="REQUEST_CHANGES")
    assert "changes were requested after it" in bot.run(200)
    bot.comment(bot.reviews[0]["body"])   # the old signature, posted again
    assert "changes were requested after it" in bot.run(200)
    assert not bot.merged


def test_a_new_touch_after_requested_changes_counts(bot):
    bot.comment("no", login="bill", state="REQUEST_CHANGES")
    bot.now += 60
    bot.approve()
    bot.run()
    bot.run(120)
    assert bot.merged == [HEAD]


@pytest.mark.parametrize("time", [None, "", "0001-01-01T00:00:00Z"])
@pytest.mark.parametrize("earlier", [False, True])
def test_requested_changes_without_a_real_time_stop_every_signature(bot, time, earlier):
    if earlier:   # sorted after the one without a time, so it must not replace it
        bot.comment("no", login="bill", state="REQUEST_CHANGES")
        bot.now += 60
    bot.approve()
    bot.comment("no", login="bill", state="REQUEST_CHANGES", submitted_at=time)
    assert "changes were requested after it" in bot.run()


@pytest.mark.parametrize("changed, why", [
    ({"flags": 0}, "the key wasn't touched"), ({"pr": 2}, "another pr"), ({"head": "b" * 40}, "another head"),
    ({"base": "trunk"}, "another base"), ({"repo": "bill/other"}, "another repo")])
def test_a_signature_for_anything_else_starts_nothing(bot, changed, why):
    bot.approve(**changed)
    assert why in bot.run()
    bot.run(500)
    assert not bot.merged and not bot.sent


def test_a_push_during_the_wait_ends_it(bot):
    bot.approve()
    bot.run()
    bot.pr["head"]["sha"] = "b" * 40
    assert "signed for another head" in bot.run(200)
    bot.pr["head"]["sha"] = HEAD   # the old commit comes back: the wait starts over
    assert "waiting" in bot.run()
    assert not bot.merged and len(bot.sent) == 2


def test_no_message_no_merge(bot):
    def fail(text):
        raise OSError("https://api.telegram.org/botSECRET/")
    bot.approve()
    bot.send = fail
    assert "the message failed (OSError): not merging" in bot.run()
    assert "SECRET" not in bot.run(500) and not bot.merged
    bot.send = bot.sent.append
    assert "waiting" in bot.run()   # and the two minutes begin only now
    bot.run(120)
    assert bot.merged == [HEAD]


@pytest.mark.parametrize("damage", ["{", "[]", '{"bill/demo#1": 5}', '{"bill/demo#1": {"since": "x"}}'])
def test_a_damaged_wait_file_starts_the_wait_over(bot, damage):
    bot.approve()
    bot.run()
    (bot.state / "regent-pending.json").write_text(damage)
    assert "waiting" in bot.run(500)
    assert not bot.merged and len(bot.sent) == 2


def test_a_clock_set_back_starts_the_wait_over(bot):
    bot.approve(issued=NOW - 7200)
    bot.run()
    assert "waiting" in bot.run(-3600)
    assert len(bot.sent) == 2


def test_a_wait_that_cant_be_saved_sends_nothing(bot):
    bot.approve()
    (bot.state / "regent-pending.tmp").mkdir()
    assert "key check failed: IsADirectoryError" in bot.run()
    assert not bot.sent and not bot.merged


@pytest.mark.parametrize("name", ["regent.off", "regent.allowed_signers"])
def test_switched_off_or_not_installed_only_the_web_approve_counts(bot, name):
    path = bot.state / name
    if name == "regent.off":
        path.touch()
    else:
        path.unlink()
    bot.approve()
    assert bot.run().endswith("skip bill approval required")
    bot.comment("", login="bill", state="APPROVED")
    bot.run()
    assert bot.merged == [HEAD] and not bot.sent


def test_a_fault_in_the_key_path_leaves_the_web_approve_working(bot, monkeypatch):
    def broken(log):
        raise SyntaxError

    (bot.state / "regent.allowed_signers").write_text("nonsense\n")
    bot.approve()
    assert "a signers line isn't an approval key" in bot.run()
    (bot.state / "regent-pending.json").mkdir()   # and a fault nobody expected
    (bot.state / "regent.allowed_signers").write_text(bot.key.line())
    assert "key check failed: IsADirectoryError" in bot.run()
    monkeypatch.setattr(m, "key_approvals", broken)
    assert "approvals by key are off: SyntaxError" in bot.run()
    assert not bot.merged
    bot.comment("", login="bill", state="APPROVED")
    bot.run()
    assert bot.merged == [HEAD]


def test_old_waits_are_dropped(bot):
    bot.approve()
    (bot.state / "regent-pending.json").write_text(json.dumps({"bill/x#9": {"head": "", "signature": "", "since": 5}}))
    bot.run()
    assert list(json.loads((bot.state / "regent-pending.json").read_text())) == ["bill/demo#1"]


@pytest.mark.parametrize("with_regent", [True, False])
def test_it_loads_the_way_the_service_starts_it(tmp_path, with_regent):
    # python3 -I -S leaves the script's own folder out of the import path.
    for name in ("qf_merge.py", "regent.py") if with_regent else ("qf_merge.py",):
        shutil.copy(FOLDER / name, tmp_path)
    code = (f"import runpy; g = runpy.run_path({str(tmp_path / 'qf_merge.py')!r}); "
            "print(type(g['key_approvals'](print)).__name__)")
    done = subprocess.run([sys.executable, "-I", "-S", "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == ("Waiting" if with_regent else "NoneType")
    assert not (tmp_path / "__pycache__").exists()


class Answer:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def test_the_message_goes_to_his_chat(tmp_path, monkeypatch):
    calls, answers = [], [b'{"ok": true}', b'{"ok": false}']

    class Opener:
        def open(self, request, timeout):
            calls.append((request.full_url, json.loads(request.data), timeout))
            return Answer(answers.pop(0))

    monkeypatch.setattr(m, "STATE", tmp_path)
    monkeypatch.setattr(m.urllib.request, "build_opener", lambda *handlers: Opener())
    path = tmp_path / "regent-telegram"
    path.write_text("12:abc 77\n")
    path.chmod(0o600)
    m.telegram("hello")
    assert calls == [("https://api.telegram.org/bot12:abc/sendMessage", {"chat_id": "77", "text": "hello"}, 20)]
    with pytest.raises(RuntimeError):
        m.telegram("hello")
    path.chmod(0o644)   # anyone could read it: refused before anything is sent
    with pytest.raises(ValueError):
        m.telegram("hello")
    assert len(calls) == 2
