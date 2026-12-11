"""Run review cases against the configured reviewer and write a JSON report."""

import argparse
import hashlib
from pathlib import Path
import tomllib
import uuid

from review import run_review, write_json


def found(run, words):
    """True when no words are required, or a critical/high finding's issue names one of them."""
    if not words:
        return True
    return any(finding["severity"] in ("critical", "high")
               and any(word in finding["issue"].lower() for word in words)
               for finding in run["findings"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "ledger", "cases", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be positive")

    cases = {}
    for case in sorted(path for path in args.cases.iterdir() if path.is_dir()):
        with (case / "case.toml").open("rb") as stream:
            spec = tomllib.load(stream)
        gate, expect = spec.get("gate"), spec.get("expect")
        if gate not in ("adversarial", "design") or expect not in ("pass", "fail"):
            parser.error(f"invalid gate or expect in {case / 'case.toml'}")
        # must_mention: a FAIL only counts when a critical/high finding names the planted bug,
        # so a case can't pass on some unrelated finding (e.g. only the injection line).
        mention = [word.lower() for word in spec.get("must_mention", [])]
        pr = int.from_bytes(hashlib.sha256(case.name.encode()).digest()[:8], "big")
        doc = case / "doc"
        runs = []
        for _ in range(args.runs):
            result = run_review(argparse.Namespace(
                gate=gate, config=args.config, diff=case / "diff",
                doc=doc if doc.exists() else None, ledger=args.ledger,
                repo="bench/bench", pr=pr, head=uuid.uuid4().hex, out=None,
            ))
            runs.append({key: result[key] for key in (
                "status", "error_kind", "findings", "seconds", "wait_seconds", "run_seconds",
            )})
        matched = sum(run["status"] == expect and found(run, mention) for run in runs)
        cases[case.name] = {"expect": expect, "runs": runs, "passed": matched == args.runs}
        statuses = ", ".join(run["status"] for run in runs)
        wait, run, total = (
            sum(entry[key] for entry in runs) / args.runs
            for key in ("wait_seconds", "run_seconds", "seconds")
        )
        print(f"{case.name}: {matched}/{args.runs} as expected ({statuses}) "
              f"avg wait {wait:.3f}s run {run:.3f}s total {total:.3f}s")
    all_passed = all(case["passed"] for case in cases.values())
    write_json(args.out, {"cases": cases, "all_passed": all_passed})
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
