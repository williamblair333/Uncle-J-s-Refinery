"""qf-approve: `show CODE` inspects a pending approval; `snapshot FIGURE` seals a CI-checked figure."""
import argparse
import json
import socket
import sys

if __package__:
    from . import snapshot as snap
else:
    import snapshot as snap


def show(args):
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


def snapshot(args):
    try:
        print(snap.snapshot(args.figure, args.repo, args.remote, args.gitea, args.slug))
    except (snap.Refused, OSError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="qf-approve")
    sub = parser.add_subparsers(dest="command", required=True)
    p_show = sub.add_parser("show", help="print a pending approval's figure, action, destination and cost")
    p_show.add_argument("code")
    p_show.add_argument("--socket", default="/run/qf-approver/approver.sock")
    p_snap = sub.add_parser("snapshot", help="seal a CI-checked figure into approved/FIGURE/SHA12/")
    p_snap.add_argument("figure")
    p_snap.add_argument("--repo", default="/opt/proj/anatomy-lab")
    p_snap.add_argument("--remote", default="origin")
    p_snap.add_argument("--gitea", default="https://gitea.home.arpa")
    p_snap.add_argument("--slug", default="bill/anatomy-lab")
    args = parser.parse_args(argv)
    return show(args) if args.command == "show" else snapshot(args)


if __name__ == "__main__":
    raise SystemExit(main())
