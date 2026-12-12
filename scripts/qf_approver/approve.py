"""Inspect a pending approval over the local service socket."""
import argparse
import json
import socket
import sys


def main():
    parser = argparse.ArgumentParser(prog="qf-approve")
    parser.add_argument("command", choices=["show"])
    parser.add_argument("code")
    parser.add_argument("--socket", default="/run/qf-approver/approver.sock")
    args = parser.parse_args()
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(5)
            client.connect(args.socket)
            client.sendall(json.dumps(dict(op="show", code=args.code)).encode() + b"\n")
            with client.makefile("rb") as stream:
                reply = json.loads(stream.readline())
        if not reply["ok"]:
            print(reply["error"], file=sys.stderr)
            return 1
        for key in ("figure", "action", "dest", "cost_usd", "item_sha256"):
            print(f'{key}: {reply["pending"][key]}')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
