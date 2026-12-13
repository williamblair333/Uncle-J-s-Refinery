"""Check a run's elapsed time against the base branch's budget."""

from decimal import Decimal
from pathlib import Path
import sys

if __package__:
    from .common import FAIL, NOT_CONFIGURED, PASS, gate_parser, load_config, run_gate
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from common import FAIL, NOT_CONFIGURED, PASS, gate_parser, load_config, run_gate


def evaluate(argv):
    parser = gate_parser()
    parser.add_argument("--elapsed-min", type=Decimal, required=True)
    parser.add_argument("--repo", required=True)
    args = parser.parse_args(argv)
    budget = load_config(args.config).get("budget", {})
    if "max_min" not in budget:
        if args.repo in {"spore", "bill/spore"}:
            return FAIL, "budget not configured in .quality/gates.toml (spore's STANDARDS.md figure pending): failing closed"
        return NOT_CONFIGURED, "budget not configured: not a pass"

    elapsed = args.elapsed_min
    maximum = budget["max_min"]
    if type(maximum) is not int or maximum < 0 or not elapsed.is_finite() or elapsed < 0:
        raise ValueError("Invalid budget or elapsed time")
    status = PASS if elapsed <= maximum else FAIL
    return status, f"took {elapsed} min, budget {maximum}"


def main(argv=None):
    return run_gate("budget", lambda: evaluate(argv))


if __name__ == "__main__":
    raise SystemExit(main())
