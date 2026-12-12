"""Single-request transport and shared QF wrapper arguments."""
import argparse
import json
import os
from pathlib import Path
import re
import socket

if __package__:
    from .log import unique_object
else:
    from log import unique_object

SOCKET = "/run/qf-approver/approver.sock"


def request(fields, socket_path=SOCKET, timeout=16 * 60):
    line = json.dumps({**fields, "op": "request"}, allow_nan=False).encode() + b"\n"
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


def approved(reply):
    return reply.get("ok") is True and reply.get("decision") == "approved"


def failure(reply):
    if reply.get("ok") is not True:
        return reply.get("error") or "approval failed"
    return reply.get("decision") or "missing decision"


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
