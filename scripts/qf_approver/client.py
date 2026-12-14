"""Single-request transport and shared QF wrapper arguments."""
import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import socket
import sys

if __package__:
    from .log import unique_object
else:
    from log import unique_object

SOCKET = "/run/qf-approver/approver.sock"


def request(fields, socket_path=SOCKET, timeout=16 * 60):
    return _exchange({**fields, "op": "request"}, socket_path, timeout)


def verify(expect_head, min_seq, socket_path=SOCKET, timeout=60):
    fields = {"op": "verify", "expect_head": expect_head, "min_seq": min_seq}
    return _exchange(fields, socket_path, timeout)


def item(sha12, socket_path=SOCKET, timeout=60):
    return _exchange({"op": "item", "sha12": sha12}, socket_path, timeout)


def _exchange(fields, socket_path, timeout):
    line = json.dumps(fields, allow_nan=False).encode() + b"\n"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(timeout)
        sock.connect(os.fspath(socket_path))
        sock.sendall(line)
        with sock.makefile("rb") as stream:
            raw = stream.readline(65537)
    if len(raw) > 65536 or not raw.endswith(b"\n"):
        raise ValueError("invalid approval reply")
    reply = json.loads(raw.decode(), object_pairs_hook=unique_object)
    if not isinstance(reply, dict):
        raise ValueError("expected approval object")
    return reply


def record_anchor(reply):
    seq, head = reply["seq"], reply["head12"]
    if type(seq) is not int or seq < 0 or not isinstance(head, str) or not re.fullmatch("[0-9a-f]{12}", head):
        raise ValueError("invalid anchor")
    # Older services supply only the head until William reinstalls.
    genesis = reply.get("genesis12")
    if genesis is not None and (not isinstance(genesis, str) or not re.fullmatch("[0-9a-f]{12}", genesis)):
        raise ValueError("invalid genesis")
    path = Path.home() / ".local/state/quality-framework/approver-anchors.log"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    hashes = f"{head} {genesis}" if genesis else head
    line = f"{seq} {hashes} {datetime.now(UTC).isoformat()}\n".encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        if os.write(fd, line) != len(line):
            raise OSError("short anchor write")
        os.fsync(fd)
    finally:
        os.close(fd)


def anchor_if_present(reply):
    if "seq" in reply and "head12" in reply:
        try:
            record_anchor(reply)
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"warning: could not record approver anchor: {exc}", file=sys.stderr)


def approved(reply):
    return reply.get("ok") is True and reply.get("decision") == "approved"


def failure(reply):
    if reply.get("ok") is not True:
        return reply.get("error") or "approval failed"
    decision = reply.get("decision") or "missing decision"
    # Proof row 7 (12-13): a bare "denied" couldn't say whether a human or the service refused.
    reason = reply.get("reason")
    return f"{decision}: {reason}" if isinstance(reason, str) and reason else decision


def figure(value):
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", value):
        raise argparse.ArgumentTypeError("invalid figure")
    return value


def parser(prog):
    args = argparse.ArgumentParser(prog=prog)
    args.add_argument("figure", type=figure, metavar="FIGURE")
    args.add_argument("--repo", type=Path, default=Path.cwd())
    args.add_argument("--socket", default=SOCKET)
    return args


def invention(repo, name):
    for folder in ("figures", "inventions"):
        try:
            with (repo / folder / name / "SOURCE.md").open(encoding="utf-8") as source:
                if any(re.fullmatch(r"invention:\s*yes\s*", line, re.I) for line in source):
                    return True
        except FileNotFoundError:
            continue
    return False
