"""qf-actions verify|summary --log PATH"""
import argparse
import json
from pathlib import Path

if __package__:
    from .log import verify
else:
    from log import verify


def main():
    parser = argparse.ArgumentParser(prog="qf-actions")
    parser.add_argument("command", choices=("verify", "summary"))
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--expect-head")
    parser.add_argument("--min-seq", type=int)
    args = parser.parse_args()
    try:
        result = verify(args.log, args.expect_head, args.min_seq)
    except (OSError, ValueError) as exc:
        print(exc)
        return 1
    if args.command == "summary":
        print(json.dumps(result))
    else:
        print(f"ok {result['last_seq']} lines head {result['head_sha256'][:12]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
