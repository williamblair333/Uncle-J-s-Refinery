"""Local decision service. No requested action is executed here."""
import argparse
import json
import math
import os
import re
import signal
import socketserver
import sys
from contextlib import contextmanager
from pathlib import Path

if __package__:
    from . import log
    from .telegram import CODE, Channel
else:
    import log
    from telegram import CODE, Channel

LIMIT = 64 * 1024
BLOCKED = {
    "publish": "publishing blocked",
    "print": "printer parked",
    "wipe": "approved sheets are never overwritten",
}


def decide(request, cap, channel=None):
    action = request["action"]
    if action in BLOCKED:
        return "blocked", BLOCKED[action]
    if action == "spend" and request["cost_usd"] > cap:
        return "denied", "spend cap exceeded"
    if channel is None:
        return "denied", "no approval channel yet"
    try:
        answer = channel.ask(request)
    except Exception:
        return "denied", "approval channel error"
    if answer == "approved":
        return "approved", "approved by human"
    return "denied", "not approved"


def parse(line):
    if len(line) > LIMIT or not line.endswith(b"\n"):
        raise ValueError("expected one line up to 64 KiB")
    try:
        data = json.loads(line.decode(), object_pairs_hook=log.unique_object)
    except (ValueError, RecursionError):
        raise ValueError("invalid JSON") from None
    if isinstance(data, dict) and data.get("op") == "show" and set(data) == {"op", "code"}:
        return data
    if not isinstance(data, dict) or set(data) != {"op", *log.FIELDS, "wrapper"}:
        raise ValueError("invalid request fields")
    if data["op"] != "request":
        raise ValueError("invalid op")
    log.validate(data)
    return data


class Handler(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        try:
            request = parse(self.rfile.readline(LIMIT + 1))
        except (ValueError, TimeoutError) as exc:
            reply = {"ok": False, "error": str(exc)}
        else:
            reply = self.respond(request)
        self.wfile.write(json.dumps(reply).encode() + b"\n")

    def respond(self, request):
        channel = self.server.channel
        if request["op"] == "show":
            code = request["code"]
            if channel is not None and isinstance(code, str) and re.fullmatch(CODE, code):
                pending = channel.show(code)
                if pending is not None:
                    return {"ok": True, "pending": {k: pending[k] for k in (*log.FIELDS, "wrapper")}}
            return {"ok": False, "error": "unknown code"}
        decision, reason = decide(request, self.server.cap, channel)
        try:
            record = log.append(self.server.path, request, decision, reason)
        except (OSError, ValueError) as exc:
            print(f"log append failed: {exc}", file=sys.stderr)
            return {"ok": False, "error": "log append failed"}
        return {"ok": True, **record}


class Server(socketserver.ThreadingUnixStreamServer):
    request_queue_size = 128
    channel = None


def prepare_log(state):
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = state / "actions.log"
    with log.locked(path):
        with open(path, "ab", opener=log.private_opener):
            pass
        log.verify(path)
    return path


@contextmanager
def open_server(address, state, cap=0):
    path = prepare_log(state)
    with Server(str(address), Handler, bind_and_activate=False) as server:
        server.path = path
        server.cap = cap
        previous = os.umask(0o117)
        try:
            server.server_bind()
        finally:
            os.umask(previous)
        try:
            os.chmod(address, 0o660)
            server.server_activate()
            yield server
        finally:
            address.unlink(missing_ok=True)


def stop(signum, frame):
    raise SystemExit(0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--spend-cap-usd", type=float, default=0)
    parser.add_argument("--approval-dir", type=Path)
    args = parser.parse_args()
    if not math.isfinite(args.spend_cap_usd) or args.spend_cap_usd < 0:
        parser.error("invalid spend cap")
    signal.signal(signal.SIGTERM, stop)
    try:
        with open_server(args.socket, args.state_dir, args.spend_cap_usd) as server:
            if args.approval_dir is not None:
                server.channel = Channel.from_dir(args.approval_dir)
            if server.channel is not None:
                server.channel.start()
            try:
                server.serve_forever()
            finally:
                if server.channel is not None:
                    server.channel.close()
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
