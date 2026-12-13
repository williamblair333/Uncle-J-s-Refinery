"""Run the floor gates for one PR using the trusted workflow's base config."""

from decimal import Decimal
import os
from pathlib import Path
import re
import subprocess
import sys
import time

if __package__:
    from .common import FAIL, NOT_CONFIGURED, PASS, gate_parser, load_config
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from common import FAIL, NOT_CONFIGURED, PASS, gate_parser, load_config


GATES_DIR = Path(__file__).resolve().parent
DEFAULT_TIMEOUT = 600


def fast_timeout(config):
    try:
        section = load_config(config).get("fast_tests")
    except (OSError, ValueError):
        return DEFAULT_TIMEOUT  # The subprocess will report the config error.
    minutes = section.get("timeout_min") if isinstance(section, dict) else None
    if type(minutes) is int and minutes > 0:
        return (minutes + 5) * 60
    return DEFAULT_TIMEOUT


def run_check(runner, config_args, script, name, args, timeout=DEFAULT_TIMEOUT, *, prefetch=False):
    command = ["python3", "-I", str(GATES_DIR / f"{script}.py")]
    if prefetch:
        command.append("prefetch")
    try:
        result = runner([*command, *config_args, *args], capture_output=True,
                        text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return FAIL, f"timed out after {timeout} seconds"
    except OSError:
        return FAIL, "could not start gate subprocess"

    record = re.compile(rf"({PASS}|{FAIL}|{NOT_CONFIGURED}) {name}: (.+)")
    for line in reversed((result.stdout or "").splitlines()):
        match = record.fullmatch(line)
        if match:
            status, reason = match.groups()
            if result.returncode == (0 if status == PASS else 1):
                return (PASS if status == PASS else FAIL), reason
            return FAIL, f"inconsistent gate status (exit {result.returncode})"
    return FAIL, f"missing gate status (exit {result.returncode})"


def print_summary(rows):
    # Reasons can contain subprocess diagnostics or text from the checkout.
    # Redact the values of secret-looking variables only (GITEA_TOKEN and the like). Redacting EVERY environment
    # value also blanked short ones such as SHLVL=1, turning each "1" in a gate's reason into "[redacted]".
    secret_name = re.compile(r"TOKEN|SECRET|PASSW|PASSPHRASE|CREDENTIAL|AUTH|API_?KEY|PRIVATE", re.IGNORECASE)
    values = sorted({value for name, value in os.environ.items() if secret_name.search(name) and len(value) >= 8},
                    key=len, reverse=True)
    redact = re.compile("|".join(map(re.escape, values))) if values else None
    print(f"{'Gate':<20} {'Status':<6} {'Waived':<6} Reason")
    for name, status, reason, waived in rows:
        if redact is not None:
            reason = redact.sub("[redacted]", reason)
        reason = "".join(char if char.isprintable() else " " for char in reason)
        print(f"{name:<20} {status:<6} {'yes' if waived else 'no':<6} {reason}")


def main(argv=None, *, runner=subprocess.run, now=time.time):
    parser = gate_parser()
    for flag in ("repo-dir", "base-sha", "head-sha", "owner", "repo", "base-lock", "cache-dir"):
        parser.add_argument(f"--{flag}", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--started-at", required=True, type=Decimal)
    args = parser.parse_args(argv)
    if not args.started_at.is_finite():
        parser.error("--started-at must be a finite epoch timestamp")

    config = ["--config", args.config]
    checkout = ["--repo-dir", args.repo_dir, "--head-sha", args.head_sha]
    fast_args = [*checkout, "--base-lock", args.base_lock, "--cache-dir", args.cache_dir]
    timeout = fast_timeout(args.config)
    checks = [
        ("fast_tests prefetch", "fast_tests",
         run_check(runner, config, "fast_tests", "fast_tests", fast_args, timeout, prefetch=True)),
        ("fast_tests", "fast_tests",
         run_check(runner, config, "fast_tests", "fast_tests", [*fast_args, "--stream", "--network-off"], timeout)),
        ("secret_scan", "secret_scan",
         run_check(runner, config, "leak_scan", "secret_scan", [*checkout, "--base-sha", args.base_sha])),
    ]
    elapsed = (Decimal(str(now())) - args.started_at) / 60
    checks.append(("budget", "budget", run_check(runner, config, "budget", "budget",
                   ["--elapsed-min", f"{elapsed:.1f}", "--repo", f"{args.owner}/{args.repo}"])))

    waiver_args = [*checkout, "--owner", args.owner, "--repo", args.repo, "--pr", str(args.pr)]
    validation, validation_reason = run_check(
        runner, config, "waivers", "waivers", [*waiver_args, "--failing-check", "-"],
    )
    rows = []
    for label, name, (status, check_reason) in checks:
        waived = False
        if status == FAIL:
            lookup, lookup_reason = run_check(
                runner, config, "waivers", "waivers", [*waiver_args, "--failing-check", name],
            )
            # Check against the validation report because waiver names can contain the suffix.
            waived = (validation == PASS and lookup == PASS
                      and lookup_reason == validation_reason + " (failing check waived)")
        rows.append((label, status, check_reason, waived))
    rows.append(("waivers", validation, validation_reason, False))
    print_summary(rows)
    return 0 if all(status == PASS or waived for _, status, _, waived in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
