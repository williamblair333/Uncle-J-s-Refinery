import hashlib
import io
import json
import socket
from threading import Thread
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from scripts.qf_approver import client, send, service, spend

DATA = {"sheet.html": b"original", "assets/a.bin": b"\x00\xff"}
ITEM = hashlib.sha256(b"".join(
    name.encode() + b"\0" + hashlib.sha256(data).hexdigest().encode() + b"\n"
    for name, data in sorted(DATA.items())
)).hexdigest()
SHA = ITEM[:12]


class Channel:
    answer = "approved"
    during = None
    calls = 0

    def ask(self, request, seq, head12):
        self.calls += 1
        if self.during:
            self.during()
        return self.answer


@pytest.fixture
def layout(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    source = tmp_path / "approved/x" / SHA
    handoff = tmp_path / "handoff"
    address = tmp_path / "s"
    opts = ["--repo", str(tmp_path), "--socket", str(address)]
    return SimpleNamespace(repo=tmp_path, source=source, handoff=handoff, address=address,
                           target=handoff / "attorney/x" / SHA,
                           send=["x", SHA, "attorney", "--handoff", str(handoff), *opts],
                           opts=opts, log=tmp_path / "state/actions.log")


def populate(root):
    for name, data in DATA.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


@pytest.fixture
def approved(layout):
    populate(layout.source)
    return layout


@pytest.fixture
def channel(layout, monkeypatch):
    fake = Channel()
    # The pre-bot service calls ask_human directly.
    if hasattr(service, "ask_human"):
        monkeypatch.setattr(service, "ask_human", fake.ask)
    state = layout.log.parent
    with socket.socket(socket.AF_UNIX) as probe:
        try:
            probe.bind(str(layout.repo / "probe"))
        except PermissionError:
            bound = False
        else:
            bound = True
    if bound:
        with service.open_server(layout.address, state, cap=10) as server:
            server.channel = fake
            thread = Thread(target=server.serve_forever, args=(0.01,))
            thread.start()
            try:
                yield fake
            finally:
                server.shutdown()
                thread.join()
        return

    # Same service handler and log in sandboxes that prohibit AF_UNIX bind.
    with service.Server(str(layout.address), service.Handler, bind_and_activate=False) as server:
        server.path = service.prepare_log(state)
        server.cap = 10
        server.channel = fake

        def exchange(line):
            connection = Mock()
            connection.makefile.return_value = io.BytesIO(line)
            server.finish_request(connection, "")
            connection.sendall.assert_called_once()
            sock.makefile.return_value = io.BytesIO(bytes(connection.sendall.call_args.args[0]))

        sock = Mock()
        sock.sendall.side_effect = exchange
        transport = MagicMock()
        transport.socket.return_value.__enter__.return_value = sock
        monkeypatch.setattr(client, "socket", transport)
        yield fake


def clean(layout):
    assert not layout.target.exists()
    assert not list(layout.handoff.rglob(".stage-*"))


@pytest.mark.parametrize("folder", ["figures", "inventions", None])
def test_send(approved, channel, folder, capsys):
    if folder:
        path = approved.repo / folder / "x/SOURCE.md"
        path.parent.mkdir(parents=True)
        path.write_text("title: sheet\nInvention: YES  \n")

    def change_source():
        time.sleep(0.02)
        (approved.source / "sheet.html").write_bytes(b"changed")

    channel.during = change_source
    assert send.main(approved.send) == 0
    assert channel.calls == 1
    row = json.loads(approved.log.read_text())  # extra log lines fail decoding
    assert row["invention"] is bool(folder)
    assert row["item_sha256"] == ITEM and row["wrapper"] == "qf-send/1"
    assert row["dest"] == "attorney" and row["cost_usd"] == 0
    target = approved.target
    output = capsys.readouterr().out
    assert "approved" in output and str(target) in output
    assert not list(approved.handoff.rglob(".stage-*"))
    for parent in (target.parent, target.parent.parent):
        assert parent.stat().st_mode & 0o777 == 0o700
    for directory in (target, target / "assets"):
        assert directory.stat().st_mode & 0o777 == 0o555
        directory.chmod(0o700)  # allow pytest cleanup
    for name, data in DATA.items():
        assert (target / name).read_bytes() == data
        assert (target / name).stat().st_mode & 0o777 == 0o444


def test_denied(approved, channel):
    channel.answer = "denied"
    assert send.main(approved.send) == 1
    assert json.loads(approved.log.read_text())["decision"] == "denied"
    assert channel.calls == 1
    anchors = approved.repo / ".local/state/quality-framework/approver-anchors.log"
    head = hashlib.sha256(approved.log.read_bytes()[:-1]).hexdigest()[:12]
    assert anchors.read_text().split()[:2] == ["1", head]
    clean(approved)


def test_missing_socket(approved):
    assert send.main(approved.send) == 1
    clean(approved)


@pytest.mark.parametrize("case", ["missing", "empty", "changed", "link", "directory-link"])
def test_local_refusal(layout, channel, case, capsys):
    populate(layout.repo / "figures/x")
    if case == "empty":
        layout.source.mkdir(parents=True)
    elif case == "changed":
        populate(layout.source)
        (layout.source / "sheet.html").write_bytes(b"changed")
    elif case in ("link", "directory-link"):
        populate(layout.source)
        path = layout.source / ("sheet.html" if case == "link" else "assets")
        path.rename(layout.repo / "original")
        path.symlink_to(layout.repo / "original")
    assert send.main(layout.send) == 1
    error = capsys.readouterr().err
    if case in ("missing", "empty"):
        assert "no approved copy" in error
    elif case == "changed":
        assert "approved copy changed" in error
    assert channel.calls == 0 and layout.log.read_bytes() == b""
    clean(layout)


def test_existing_empty_target(approved, channel):
    approved.target.mkdir(parents=True)
    assert send.main(approved.send) == 1
    assert list(approved.target.iterdir()) == []
    assert not list(approved.handoff.rglob(".stage-*"))


@pytest.mark.parametrize("amount,answer,status,asks", [
    ("2.5", "approved", 0, 1), ("2.5", "denied", 1, 1), ("11", "approved", 1, 0),
])
def test_spend(layout, channel, amount, answer, status, asks, capsys):
    channel.answer = answer
    assert spend.main(["x", amount, "filing", *layout.opts]) == status
    assert channel.calls == asks
    row = json.loads(layout.log.read_text())
    assert row["decision"] == ("denied" if status else "approved")
    assert row["decision"] in capsys.readouterr().out
    assert row["cost_usd"] == float(amount) and row["dest"] == "other"
    assert row["wrapper"] == "qf-spend/1"
    item = f"x\0{float(amount):.2f}\0filing"
    assert row["item_sha256"] == hashlib.sha256(item.encode()).hexdigest()


@pytest.mark.parametrize("args", [
    ["../x", SHA, "attorney"], ["x", "abc", "attorney"], ["x", SHA, "gallery"],
    ["x", "-1", "fee"], ["x", "nan", "fee"], ["x", "inf", "fee"],
    ["x", "1", ""], ["x", "1", "a\nb"], ["x", "1", "x" * 201],
])
def test_bad_args(args):
    with pytest.raises(SystemExit) as error:
        (send if SHA in args or "attorney" in args else spend).main(args)
    assert error.value.code == 2


@pytest.mark.parametrize("response", [
    b'{"ok":false,"decision":"approved"}\n',
    b'{"ok":1,"decision":"approved"}\n',
    b'{"ok":true,"decision":"blocked"}\n',
    b'{"ok":true,"decision":"approved","decision":"approved"}\n',
    b'broken\n', b'[]\n', b'', TimeoutError("timed out"),
])
def test_failed_reply_no_retry(approved, monkeypatch, response):
    transport = MagicMock()
    sock = transport.socket.return_value.__enter__.return_value
    if isinstance(response, TimeoutError):
        sock.makefile.return_value.__enter__.return_value.readline.side_effect = response
    else:
        sock.makefile.return_value = io.BytesIO(response)
    monkeypatch.setattr(client, "socket", transport)
    assert send.main(approved.send) == 1
    sock.connect.assert_called_once()
    sock.sendall.assert_called_once()
    line = sock.sendall.call_args.args[0]
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    assert json.loads(line)["op"] == "request"
    clean(approved)
