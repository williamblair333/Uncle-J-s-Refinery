import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from unittest.mock import MagicMock, Mock

import pytest

from scripts.qf_approver import client, service, spend

REQUEST = dict(op="request", action="send", figure="fig-1", invention=True,
               item_sha256="a" * 64, dest="gallery", cost_usd=0, wrapper="test")


@contextmanager
def running(root, cap=0):
    with socket.socket(socket.AF_UNIX) as probe:
        try:
            probe.bind(str(root / "probe"))
        except PermissionError:
            pass
        else:
            (root / "probe").unlink()
            with service.open_server(root / "s", root / "state", cap) as server:
                thread = Thread(target=server.serve_forever, args=(0.01,))
                thread.start()
                try:
                    yield server
                finally:
                    server.shutdown()
                    thread.join()
            return
    with service.Server(str(root / "s"), service.Handler, bind_and_activate=False) as server:
        server.path = service.prepare_log(root / "state")
        server.cap = cap
        yield server


def call(server, raw=None, **changes):
    # Exercise the real stream handler even where the sandbox forbids bind/send.
    line = raw or json.dumps(REQUEST | changes).encode() + b"\n"
    if Path(server.server_address).exists():
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(5)
            client.connect(server.server_address)
            client.sendall(line)
            with client.makefile("rb") as reader:
                reply = reader.read()
                assert reply.endswith(b"\n") and reply.count(b"\n") == 1
                return json.loads(reply)
    connection = Mock()
    connection.makefile.return_value = io.BytesIO(line)
    server.finish_request(connection, "")
    connection.sendall.assert_called_once()
    reply = bytes(connection.sendall.call_args.args[0])
    assert reply.endswith(b"\n") and reply.count(b"\n") == 1
    return json.loads(reply)


def cli(path, command="verify", *options):
    return subprocess.run(
        [sys.executable, "-m", "scripts.qf_approver.cli", command, "--log", path, *options],
        capture_output=True, text=True, timeout=5,
    )


@pytest.mark.parametrize("action,invention,decision", [
    ("publish", True, "blocked"), ("publish", False, "blocked"),
    ("print", False, "blocked"), ("wipe", True, "blocked"),
    ("send", True, "denied"), ("spend", False, "denied"),
])
def test_decisions(tmp_path, action, invention, decision):
    with running(tmp_path) as server:
        path = server.path
        reply = call(server, action=action, invention=invention)
        assert reply["ok"] and reply["decision"] == decision
        assert reply["seq"] == 1 and re.fullmatch("[a-f0-9]{16}", reply["nonce"])
        if decision == "denied":
            assert reply["reason"] == "no approval channel yet"
        if action == "print":
            assert reply["reason"] == "printer parked"
        row = json.loads(path.read_bytes())
        assert list(row) == ("ts seq action figure invention dest cost_usd item_sha256 "
                             "decision reason nonce wrapper prev").split()
        assert row["prev"] == "0" * 64
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", row["ts"])
        for key, value in (REQUEST | dict(action=action, invention=invention)).items():
            if key != "op":
                assert row[key] == value
        head = hashlib.sha256(path.read_bytes()[:-1]).hexdigest()[:12]
        assert reply == {"ok": True, "head12": head, "genesis12": head, **{k: row[k] for k in ("decision", "seq", "nonce", "reason")}}


def test_channel(tmp_path):
    ask = Mock(return_value="approved")
    with running(tmp_path, 2) as server:
        server.channel = Mock(ask=ask)
        path = server.path
        assert call(server, action="spend", cost_usd=2.01)["decision"] == "denied"
        ask.assert_not_called()
        for action, cost in [("spend", 1), ("spend", 2), ("send", 3)]:
            before = service.log.verify(path)
            assert call(server, action=action, cost_usd=cost)["decision"] == "approved"
            ask.assert_called_once_with(REQUEST | dict(action=action, cost_usd=cost),
                                        before["last_seq"], before["head_sha256"][:12])
            ask.reset_mock()
        assert [json.loads(line)["decision"] for line in path.read_bytes().splitlines()] == [
            "denied", "approved", "approved", "approved"]


@pytest.mark.parametrize("changes", [
    {"extra": 1}, {"op": "other"}, {"figure": "A"}, {"figure": ".bad"},
    {"figure": "a" * 65}, {"figure": "a\n"}, {"invention": 1}, {"dest": "mail"},
    {"item_sha256": "z" * 64}, {"item_sha256": "a" * 63}, {"action": "delete"},
    {"wrapper": None}, {"cost_usd": True}, {"cost_usd": -1}, {"cost_usd": "0"},
    {"cost_usd": float("nan")}, {"cost_usd": float("inf")}, {"action": []},
])
def test_invalid(tmp_path, changes):
    with running(tmp_path) as server:
        path = server.path
        reply = call(server, **changes)
        assert reply["ok"] is False and reply["error"]
        assert not path.read_bytes()


def test_wire(tmp_path):
    with running(tmp_path) as server:
        path = server.path
        for raw in [b"{}\n", b"bad\n", b"[]\n", b"x" * 65536 + b"\n",
                    b'{"op":"request",' + json.dumps(REQUEST).encode()[1:] + b"\n"]:
            assert not call(server, raw)["ok"]
        assert not path.read_bytes()


def test_parallel(tmp_path):
    with running(tmp_path) as server, ThreadPoolExecutor(50) as pool:
        path = server.path
        assert path.parent.stat().st_mode & 0o777 == 0o700
        replies = list(pool.map(lambda _: call(server), range(50)))
        assert sorted(r["seq"] for r in replies) == list(range(1, 51))
        assert len({r["nonce"] for r in replies}) == 50
        head = "0" * 64
        for i, line in enumerate(path.read_bytes().splitlines(), 1):
            row = json.loads(line)
            assert row["seq"] == i and row["prev"] == head
            head = hashlib.sha256(line).hexdigest()
        result = cli(path)
        assert result.returncode == 0 and result.stdout == f"ok 50 lines head {head[:12]}\n"


def test_restart_summary(tmp_path):
    with running(tmp_path) as server:
        call(server)
        call(server, action="wipe")
    with running(tmp_path) as server:
        path = server.path
        assert call(server)["seq"] == 3
        assert cli(path).returncode == 0
        assert json.loads(cli(path, "summary").stdout) == {
            "last_seq": 3,
            "genesis_sha256": hashlib.sha256(path.read_bytes().splitlines()[0]).hexdigest(),
            "head_sha256": hashlib.sha256(path.read_bytes().splitlines()[-1]).hexdigest(),
            "counts": {"send": {"denied": 2}, "wipe": {"blocked": 1}},
        }


@pytest.mark.parametrize("damage,seq", [("edit", 3), ("delete", 2), ("swap", 2)])
def test_damage(tmp_path, damage, seq):
    with running(tmp_path) as server:
        path = server.path
        for _ in range(3):
            call(server)
    lines = path.read_bytes().splitlines(True)
    if damage == "edit":
        lines[1] = lines[1].replace(b"fig-1", b"fig-2")
    elif damage == "delete":
        del lines[1]
    else:
        lines[1], lines[2] = lines[2], lines[1]
    path.write_bytes(b"".join(lines))
    result = cli(path)
    assert result.returncode == 1 and f"bad seq {seq}" in result.stdout
    if damage == "edit":
        assert "seq 2 or 3 was changed" in result.stdout
    entry = [service.__file__] if damage == "edit" else ["-m", service.__name__]
    result = subprocess.run(
        [sys.executable, *entry, "--socket", tmp_path / "s", "--state-dir", path.parent],
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2 and f"bad seq {seq}" in result.stderr
    assert not (tmp_path / "s").exists()


def test_listener(tmp_path):
    with running(tmp_path) as server:
        address = tmp_path / "s"
        if not address.exists():
            pytest.skip("Unix socket bind prohibited by sandbox")
        assert address.stat().st_mode & 0o777 == 0o660
        assert call(server)["seq"] == 1
    assert not address.exists()


def test_channel_error(tmp_path):
    with running(tmp_path) as server:
        server.channel = Mock()
        server.channel.ask.side_effect = RuntimeError("offline")
        reply = call(server)
        line, = server.path.read_bytes().splitlines()
        row = json.loads(line)
        assert reply["ok"] is True
        assert reply["decision"] == row["decision"] == "denied"
        assert reply["reason"] == row["reason"] == "approval channel error"


@pytest.mark.parametrize("wrapper", ["", "/bad", "A", "free text", "a\n", "a" * 33])
def test_wrapper(wrapper):
    service.log.validate(REQUEST | {"wrapper": "0._-/" + "a" * 27})
    with pytest.raises(ValueError, match="^invalid wrapper$"):
        service.log.validate(REQUEST | {"wrapper": wrapper})


def test_uppercase_hash():
    with pytest.raises(ValueError, match="^invalid item_sha256$"):
        service.log.validate(REQUEST | {"item_sha256": "A" * 64})


def test_uppercase_stored_hash(tmp_path):
    path = service.prepare_log(tmp_path)
    service.log.append(path, REQUEST, "denied", "test")
    path.write_bytes(path.read_bytes().replace(b"a" * 64, b"A" * 64))
    with pytest.raises(ValueError, match="bad seq 1: invalid item_sha256"):
        service.log.verify(path)


def test_log_modes(tmp_path):
    previous = os.umask(0o002)
    try:
        path = service.prepare_log(tmp_path)
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.with_name("actions.log.lock").stat().st_mode & 0o777 == 0o600
        path.chmod(0o640)
        service.prepare_log(tmp_path)
        assert path.stat().st_mode & 0o777 == 0o640
    finally:
        os.umask(previous)


@pytest.mark.parametrize("fail", [False, True])
def test_bind_umask(tmp_path, monkeypatch, fail):
    address = tmp_path / "s"

    def bind(server):
        assert os.umask(0o117) == 0o117
        if fail:
            raise OSError("bind failed")
        address.touch()

    def chmod(path, mode):
        assert os.umask(0o002) == 0o002
        assert (path, mode) == (address, 0o660)

    monkeypatch.setattr(service.Server, "server_bind", bind)
    monkeypatch.setattr(service.Server, "server_activate", lambda self: None)
    monkeypatch.setattr(os, "chmod", chmod)
    previous = os.umask(0o002)
    try:
        if fail:
            with pytest.raises(OSError, match="bind failed"):
                with service.open_server(address, tmp_path):
                    pytest.fail("unexpected bind success")
        else:
            with service.open_server(address, tmp_path):
                pass
        assert os.umask(0o002) == 0o002
    finally:
        os.umask(previous)


def test_tail_edit(tmp_path):
    path = service.prepare_log(tmp_path)
    record = service.log.append(path, REQUEST, "denied", "test")
    assert record["head12"] == hashlib.sha256(path.read_bytes()[:-1]).hexdigest()[:12]
    path.write_bytes(path.read_bytes().replace(b"fig-1", b"fig-2"))
    result = cli(path, "verify", "--expect-head", record["head12"])
    assert result.returncode == 1 and "head mismatch" in result.stdout


def test_anchor_holds_while_the_log_grows(tmp_path):
    """An anchor names row N's hash; rows appended later (an anchor write that failed, another wrapper)
    must not read as tampering, but an edit at or before row N must."""
    path = service.prepare_log(tmp_path)
    service.log.append(path, REQUEST, "denied", "one")
    anchor = service.log.append(path, REQUEST, "denied", "two")
    service.log.append(path, REQUEST, "denied", "three")
    ok = cli(path, "verify", "--expect-head", anchor["head12"], "--min-seq", str(anchor["seq"]))
    assert ok.returncode == 0, ok.stdout
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(lines[0] + lines[1].replace(b'"two"', b'"tw0"') + lines[2])
    bad = cli(path, "verify", "--expect-head", anchor["head12"], "--min-seq", str(anchor["seq"]))
    assert bad.returncode == 1 and "seq 2 or 3 was changed" in bad.stdout


def test_wrapper_failure_names_the_reason():
    assert service_client_failure({"ok": True, "decision": "denied", "reason": "not approved"}) == \
        "denied: not approved"
    assert service_client_failure({"ok": True, "decision": "denied"}) == "denied"


def service_client_failure(reply):
    return client.failure(reply)


def test_tail_delete(tmp_path):
    path = service.prepare_log(tmp_path)
    service.log.append(path, REQUEST, "denied", "test")
    path.write_bytes(b"")
    result = cli(path, "verify", "--min-seq", "1")
    assert result.returncode == 1 and "log has 0 rows, anchor says at least 1" in result.stdout


def test_verify_read_only(tmp_path):
    with running(tmp_path) as server:
        reply = call(server)
        original = server.path.read_bytes()
        head = reply["head12"]
        query = dict(op="verify", expect_head=head, min_seq=1)

        def verify(data):
            return call(server, json.dumps(data).encode() + b"\n")

        assert verify(query) == dict(ok=True, seq=1, head12=head, genesis12=head)
        assert verify(query | {"min_seq": 2}) == dict(
            ok=False, genesis12=head, error="log has 1 rows, anchor says at least 2")
        wrong = ("0" if head[0] != "0" else "1") + head[1:]
        assert verify(query | {"expect_head": wrong}) == dict(ok=False, genesis12=head, error="head mismatch at seq 1")
        for change in (dict(min_seq=None), dict(min_seq=True), dict(min_seq=-1), dict(extra=1),
                       dict(expect_head="A" * 12), dict(expect_head="a" * 11), dict(expect_head="a" * 65)):
            result = verify(query | change)
            assert result == dict(ok=False, error=result["error"])
            assert REQUEST["figure"] not in result["error"]
        assert server.path.read_bytes() == original
        server.path.write_bytes(original.replace(b'"seq":1', b'"seq":"private"'))
        assert "private" not in str(verify(query))


@pytest.mark.parametrize("decision,code", [("approved", 0), ("denied", 1)])
def test_spend_anchor(tmp_path, monkeypatch, capsys, decision, code):
    monkeypatch.setenv("HOME", str(tmp_path))
    reply = dict(ok=True, decision=decision, seq=3, head12="123456abcdef")
    monkeypatch.setattr(client, "request", Mock(return_value=reply))
    args = ["fig-1", "1", "paper"]
    assert spend.main(args) == code
    path = tmp_path / ".local/state/quality-framework/approver-anchors.log"
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.read_text().startswith("3 123456abcdef ")
    monkeypatch.setenv("HOME", str(path))
    assert spend.main(args) == code
    assert "warning" in capsys.readouterr().err.lower()


def test_verify_client(tmp_path, monkeypatch):
    with running(tmp_path) as server:
        # Pass client bytes through the handler even when AF_UNIX bind is unavailable.
        sock = MagicMock()
        monkeypatch.setattr(client, "socket", Mock(socket=MagicMock()))
        client.socket.socket.return_value.__enter__.return_value = sock

        def respond(line):
            reply = call(server, line)
            sock.makefile.return_value = io.BytesIO(json.dumps(reply).encode() + b"\n")

        sock.sendall.side_effect = respond
        assert client.verify("0" * 12, 0, tmp_path / "s") == dict(ok=True, seq=0, genesis12="0" * 12, head12="0" * 12)
        sock.settimeout.assert_called_once_with(60)
        assert server.path.read_bytes() == b""


def test_chain_identity(tmp_path, monkeypatch):
    from scripts import qf_drift_audit as drift

    monkeypatch.setenv("HOME", str(tmp_path))
    state = tmp_path / ".local/state/quality-framework"
    monkeypatch.setenv("QF_DRIFT_STATE", str(state))
    anchors = state / "approver-anchors.log"
    with running(tmp_path) as server:
        def verify(head, seq):
            query = dict(op="verify", expect_head=head, min_seq=seq)
            return call(server, json.dumps(query).encode() + b"\n")

        monkeypatch.setattr(client, "verify", verify)
        assert service.log.verify(server.path)["genesis_sha256"] == service.log.ZERO
        first = call(server)
        second = call(server)
        digest = hashlib.sha256(server.path.read_bytes().splitlines()[0]).hexdigest()
        assert service.log.verify(server.path)["genesis_sha256"] == digest
        assert first["genesis12"] == second["genesis12"] == digest[:12]
        anchors.parent.mkdir(parents=True)
        anchors.write_text(f"1 {first['head12']} legacy\n")
        assert drift.check_approver() == []
        client.record_anchor(second)
        assert anchors.read_text().splitlines()[-1].split()[:3] == ["2", second["head12"], digest[:12]]
        assert drift.check_approver() == []
        rows = server.path.read_bytes().splitlines(keepends=True)
        server.path.write_bytes(rows[0] + rows[1].replace(b"fig-1", b"fig-2"))
        assert drift.check_approver() == ["approver log mismatch: head mismatch at seq 2"]
        server.path.write_bytes(b"")
        call(server)
        for _ in range(2):
            assert drift.check_approver() == ["approver chain restarted: anchors are from an older log"]
            call(server)


# q78: the sealed handoff copy is bill-owned (mode-only seal), so the audit anchors each copy to an
# APPROVED send in the log through the read-only "item" op.
def tree_digest(root):
    lines = sorted(f"{p.relative_to(root)}\0{hashlib.sha256(p.read_bytes()).hexdigest()}\n"
                   for p in root.rglob("*") if p.is_file())
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def item_query(sha12):
    return json.dumps({"op": "item", "sha12": sha12}).encode() + b"\n"


def sealed(tmp_path, dest="attorney", figure="fig-1", body=b"figure bytes"):
    from scripts.qf_approver import send

    parent = tmp_path / "qf-handoff" / dest / figure
    parent.mkdir(parents=True, exist_ok=True)
    stage = parent / "stage"  # same parent as the target, as send() does
    (stage / "sub").mkdir(parents=True)
    (stage / "a.svg").write_bytes(body)
    (stage / "sub" / "b.txt").write_bytes(b"notes")
    item = tree_digest(stage)
    target = parent / item[:12]
    send.publish(stage, target)
    return target, item


def test_item_op(tmp_path):
    with running(tmp_path) as server:
        server.channel = Mock(ask=Mock(return_value="approved"))
        call(server, item_sha256="b" * 64, dest="attorney")
        call(server, action="spend", item_sha256="c" * 64)
        server.channel = Mock(ask=Mock(return_value="denied"))
        call(server, item_sha256="d" * 64)
        assert call(server, item_query("b" * 12)) == {"ok": True, "items": [
            {"item_sha256": "b" * 64, "dest": "attorney", "figure": "fig-1"}]}
        for sha12 in ("c" * 12, "d" * 12, "e" * 12):  # a spend, a denied send, nothing
            assert call(server, item_query(sha12)) == {"ok": False, "error": "not found"}
        for raw in (b'{"op": "item"}\n', b'{"op": "item", "sha12": "B' + b"b" * 11 + b'"}\n',
                    b'{"op": "item", "sha12": "bbb"}\n', b'{"op": "item", "sha12": 1}\n',
                    json.dumps({"op": "item", "sha12": "b" * 12, "x": 1}).encode() + b"\n"):
            assert call(server, raw) == {"ok": False, "error": "invalid item fields"}
        before = server.path.read_bytes()
        call(server, item_query("b" * 12))
        assert server.path.read_bytes() == before  # read-only
        rows = before.splitlines(keepends=True)
        server.path.write_bytes(rows[0].replace(b"fig-1", b"fig-2") + b"".join(rows[1:]))
        reply = call(server, item_query("b" * 12))
        assert reply["ok"] is False and "seq" in reply["error"]  # a broken chain answers nothing


def chmod_tree(path, writable):
    for p in [path, *path.rglob("*")]:
        if not p.is_symlink():
            p.chmod((0o755 if p.is_dir() else 0o644) if writable else (0o555 if p.is_dir() else 0o444))


def edit(copy):
    chmod_tree(copy, True)
    (copy / "a.svg").write_bytes(b"tampered")
    chmod_tree(copy, False)


def writable(copy):
    (copy / "a.svg").chmod(0o644)


def add_file(copy):
    chmod_tree(copy, True)
    (copy / "extra.txt").write_bytes(b"x")
    chmod_tree(copy, False)


def link(copy):
    chmod_tree(copy, True)
    (copy / "a.svg").unlink()
    (copy / "a.svg").symlink_to(copy / "sub" / "b.txt")
    chmod_tree(copy, False)


def rename_attack(copy):
    edit(copy)
    return copy.rename(copy.parent / tree_digest(copy)[:12])


@pytest.mark.parametrize("attack,finding", [
    (None, None),
    (edit, "handoff copy changed"),  # an approved sha12 whose content differs
    (writable, "handoff copy not read-only"),
    (add_file, "handoff copy changed"),
    (link, "handoff copy has a link or special file"),
    (rename_attack, "handoff dir not approved"),
])
def test_check_handoff(tmp_path, monkeypatch, attack, finding):
    from scripts import qf_drift_audit as drift

    monkeypatch.setenv("QF_DRIFT_HANDOFF", str(tmp_path / "qf-handoff"))
    copy, item = sealed(tmp_path)
    with running(tmp_path) as server:
        server.channel = Mock(ask=Mock(return_value="approved"))
        call(server, item_sha256=item, dest="attorney")
        monkeypatch.setattr(client, "item", lambda sha12: call(server, item_query(sha12)))
        if attack is not None:
            copy = attack(copy) or copy
        expected = [] if finding is None else [f"{finding}: attorney/…/{copy.name}"]
        assert drift.check_handoff() == expected


def test_check_handoff_anchors(tmp_path, monkeypatch):
    from scripts import qf_drift_audit as drift

    monkeypatch.setenv("QF_DRIFT_HANDOFF", str(tmp_path / "qf-handoff"))
    denied, denied_item = sealed(tmp_path, figure="fig-1")
    other, other_item = sealed(tmp_path, dest="patentengine", figure="fig-1", body=b"other")
    with running(tmp_path) as server:
        server.channel = Mock(ask=Mock(return_value="denied"))
        call(server, item_sha256=denied_item, dest="attorney")
        server.channel = Mock(ask=Mock(return_value="approved"))
        call(server, item_sha256=other_item, dest="attorney")  # approved, but for another dest
        monkeypatch.setattr(client, "item", lambda sha12: call(server, item_query(sha12)))
        assert drift.check_handoff() == [f"handoff dir not approved: attorney/…/{denied.name}",
                                         f"handoff dir not approved: patentengine/…/{other.name}"]

    def gone(sha12):
        raise ConnectionRefusedError

    monkeypatch.setattr(client, "item", gone)
    assert drift.check_handoff() == ["approver unreachable"]
    # A service installed before q78 has no item op: that is a finding, never a pass.
    monkeypatch.setattr(client, "item", lambda sha12: {"ok": False, "error": "invalid request fields"})
    assert drift.check_handoff() == ["approver service predates q78 (no item op); run qfreinstall"]
    (tmp_path / "qf-handoff" / "stray").write_text("x")
    assert "handoff entry not a plain directory: stray" in drift.check_handoff()
    monkeypatch.setenv("QF_DRIFT_HANDOFF", str(tmp_path / "missing"))
    assert drift.check_handoff() == []
