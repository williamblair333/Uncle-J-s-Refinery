"""Validate commit-bound waivers and expose the waived check names.

Only the waiver's own file may differ between the covered commit and the PR head.
Bill's approval must be on the current PR head.
"""

from datetime import date
from os import fsdecode
from pathlib import Path
import re
import subprocess

if __package__:
    from .common import FAIL, PASS, gate_parser, gitea_get, load_config, paginated, repo_endpoint, run_gate
else:
    from common import FAIL, PASS, gate_parser, gitea_get, load_config, paginated, repo_endpoint, run_gate


_waived_checks = frozenset()


def waived(check):
    """Return whether the most recent successful validation waived this exact check."""
    return check in _waived_checks


def iso_date(value):
    if type(value) is date:
        return value
    if not isinstance(value, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        raise ValueError("Expected YYYY-MM-DD")
    return date.fromisoformat(value)


def validate(waiver, pr, head_sha, today, repo_dir, waiver_path):
    for key in ("check", "head_sha", "reason", "approver"):
        value = waiver.get(key)
        if not isinstance(value, str) or not value.strip():
            return f"missing or invalid {key}"
    if type(waiver.get("pr")) is not int or waiver["pr"] != pr:
        return "pr does not match"
    try:
        expires = iso_date(waiver.get("expires"))
    except ValueError:
        return "missing or invalid expires"
    if expires <= today:
        return "waiver expired"
    if waiver["approver"] != "bill":
        return "approver must be bill"
    covered = waiver["head_sha"]
    git = ["git", "-C", str(repo_dir)]
    ancestor = subprocess.run(
        [*git, "merge-base", "--is-ancestor", "--", covered, head_sha],
        capture_output=True, timeout=30,
    )
    if ancestor.returncode:
        return "head_sha is not an ancestor of the current head"
    diff = subprocess.run(
        [*git, "diff", "--name-only", "-z", "--no-renames", "--ignore-submodules=none",
         "--end-of-options", covered, head_sha, "--"],
        capture_output=True, timeout=30,
    )
    if diff.returncode:
        return "could not compare the waiver commit with the current head"
    paths = [path for path in fsdecode(diff.stdout).split("\0") if path and path != waiver_path]
    if paths:
        return f"changes after the waiver's commit: {', '.join(paths)}"
    return None


def evaluate(argv, get):
    global _waived_checks

    parser = gate_parser()
    parser.add_argument("--repo-dir", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--failing-check", required=True)
    parser.add_argument("--today", type=iso_date, default=date.today())
    args = parser.parse_args(argv)
    load_config(args.config)

    repo_dir = args.repo_dir.resolve()
    directory = repo_dir / ".quality" / "waivers"
    if not directory.resolve().is_relative_to(repo_dir):
        return FAIL, "waiver directory points outside the checkout"
    try:
        files = sorted(file for file in directory.iterdir() if file.suffix == ".toml")
    except FileNotFoundError:
        files = []
    checks = set()
    for file in files:
        try:
            if file.is_symlink() or not file.is_file():
                return FAIL, f"{file.name}: expected a regular waiver file"
            waiver = load_config(file)
        except (OSError, ValueError) as exc:
            return FAIL, f"{file.name}: {type(exc).__name__}"
        if error := validate(waiver, args.pr, args.head_sha, args.today,
                             repo_dir, file.relative_to(repo_dir).as_posix()):
            return FAIL, f"{file.name}: {error}"
        checks.add(waiver["check"])

    if files:
        path = f"{repo_endpoint(args.owner, args.repo)}/pulls/{args.pr}/reviews"
        try:
            approved = any(
                (review.get("user") or {}).get("login") == "bill"
                and review.get("state") == "APPROVED"
                and review.get("commit_id") == args.head_sha
                and not review.get("dismissed") and not review.get("stale")
                for review in paginated(get, path)
            )
        except Exception as exc:
            return FAIL, f"{files[0].name}: review lookup failed ({type(exc).__name__})"
        if not approved:
            return FAIL, f"{files[0].name}: no bill approval for this head"
    _waived_checks = frozenset(checks)
    reason = f"waived checks: {', '.join(sorted(checks))}" if checks else "no waivers"
    if args.failing_check in checks:
        reason += " (failing check waived)"
    return PASS, reason


def main(argv=None, *, api=None):
    global _waived_checks
    _waived_checks = frozenset()
    return run_gate("waivers", lambda: evaluate(argv, api if api is not None else gitea_get))


if __name__ == "__main__":
    raise SystemExit(main())
