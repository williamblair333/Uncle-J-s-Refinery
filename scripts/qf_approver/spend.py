"""Request approval for an expense. No payment is made."""
import hashlib
import math
import sys

if __package__:
    from . import client
else:
    import client


def main(argv=None):
    parser = client.parser("qf-spend")
    parser.add_argument("usd", type=float, metavar="USD")
    parser.add_argument("what", metavar="WHAT")
    args = parser.parse_args(argv)
    if not math.isfinite(args.usd) or args.usd < 0:
        parser.error("USD must be finite and nonnegative")
    if not 1 <= len(args.what) <= 200 or not args.what.isprintable():
        parser.error("WHAT must be 1-200 printable characters")

    item = f"{args.figure}\0{args.usd:.2f}\0{args.what}"
    try:
        reply = client.request(dict(
            action="spend", figure=args.figure, invention=client.invention(args.repo, args.figure),
            dest="other", cost_usd=args.usd, item_sha256=hashlib.sha256(item.encode()).hexdigest(),
            wrapper="qf-spend/1",
        ), args.socket)
    except (OSError, ValueError, RecursionError) as exc:
        print(exc, file=sys.stderr)
        return 1
    client.anchor_if_present(reply)
    if not client.approved(reply):
        print(client.failure(reply))
        return 1
    print("approved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
