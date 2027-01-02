"""scripts/qf-break-glass-audit.sh: alert once per flagged merge and retry failed alerts.

The audit stub writes JSON and records its argv. The alert stub records each message
as a NUL-delimited argument so multiline text still counts as a single call.
"""
import json
import os
import pathlib
import subprocess
from datetime import date, timedelta

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "qf-break-glass-audit.sh"
KEY = "bill/spore#5"
SEEN_KEY = json.dumps(["bill/spore", 5, "sha5", "break_glass_record"])
FLAGGED = [{
    "repo": "bill/spore",
    "pr": 5,
    "merged_at": "2026-12-04T10:00:00Z",
    "merged_by": "bill",
    "head_sha": "sha5",
    "findings": [{"kind": "break_glass_record", "message": "break_glass_record"}],
    "acknowledged": [],
}]


def make(tmp_path, flagged=FLAGGED, audit_exit=0, alert_result="SENT", canary_flagged=()):
    audit = tmp_path / "audit.sh"
    audit.write_text("""printf '%s\\0' "$@" > "$AUDIT_ARGV-$2"
if [ -n "$EXPECTED_TOKEN" ] && [ "$GITEA_TOKEN" != "$EXPECTED_TOKEN" ]; then exit 97; fi
if [ "$2" = qf-canary ]; then AUDIT_JSON=$CANARY_JSON; fi
while [ "$#" -gt 0 ]; do
    if [ "$1" = --json ]; then
        printf '%s\\n' "$AUDIT_JSON" > "${2:?missing JSON path}" || exit 98
        exit "$AUDIT_EXIT"
    fi
    shift
done
exit 99
""")
    alert = tmp_path / "alert.sh"
    alert.write_text("""[ "$#" -eq 1 ] || exit 99
printf '%s\\0' "$1" >> "$ALERT_LOG"
printf '%s\\n' "$ALERT_RESULT"
""")
    env = dict(
        PATH=os.environ["PATH"],
        HOME=str(tmp_path),
        QF_ONBOARD_CONFIG=str(tmp_path / "onboard.toml"),
        QF_AUDIT_STATE=str(tmp_path / "state"),
        QF_AUDIT_CMD=f"bash {audit}",
        QF_AUDIT_ALERT=f"bash {alert}",
        QF_AUDIT_RETRY_WAITS="0 0",
        GITEA_TOKEN="dummy",
        AUDIT_ARGV=str(tmp_path / "audit-argv"),
        AUDIT_JSON=json.dumps(flagged),
        CANARY_JSON=json.dumps(canary_flagged),
        AUDIT_EXIT=str(audit_exit),
        ALERT_LOG=str(tmp_path / "alerts"),
        ALERT_RESULT=alert_result,
    )
    if "TZ" in os.environ:
        env["TZ"] = os.environ["TZ"]
    return env


def run(tmp_path, env, *args):
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30,
    )


def alerts(tmp_path):
    log = tmp_path / "alerts"
    return log.read_text().split("\0")[:-1] if log.exists() else []


def seen(tmp_path):
    path = tmp_path / "state" / "break-glass-audit-seen.txt"
    return path.read_text().splitlines() if path.exists() else []


def test_flagged_merge_alerts_and_is_marked_seen(tmp_path):
    env = make(tmp_path)
    r = run(tmp_path, env)
    assert r.returncode == 0, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert KEY in message and "break_glass_record" in message
    assert SEEN_KEY in seen(tmp_path)


def test_seen_merge_does_not_alert_again(tmp_path):
    env = make(tmp_path)
    assert run(tmp_path, env).returncode == 0
    message, = alerts(tmp_path)
    r = run(tmp_path, env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert alerts(tmp_path) == [message]


def test_audit_nonzero_exit_alerts_failure(tmp_path):
    env = make(tmp_path, flagged=[], audit_exit=2)
    r = run(tmp_path, env)
    assert r.returncode == 1, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert "FAILED" in message and "exit 2" in message


def flaky_audit(tmp_path, env, failures):
    """Fail the first N audit calls, then hand over to the normal stub."""
    flaky = tmp_path / "flaky.sh"
    flaky.write_text(f"""echo call >> "{tmp_path}/calls"
if [ "$(wc -l < "{tmp_path}/calls")" -le {failures} ]; then
    echo "Audit failed: URLError"; exit 2
fi
exec {env["QF_AUDIT_CMD"]} "$@"
""")
    env["QF_AUDIT_CMD"] = f"bash {flaky}"


def test_audit_that_recovers_on_retry_does_not_alert(tmp_path):
    env = make(tmp_path, flagged=[])
    flaky_audit(tmp_path, env, failures=2)
    r = run(tmp_path, env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert alerts(tmp_path) == []
    assert r.stdout.count("URLError); retrying in 0s") == 2


def test_audit_that_keeps_failing_alerts_once_after_three_tries(tmp_path):
    env = make(tmp_path, flagged=[])
    flaky_audit(tmp_path, env, failures=99)
    r = run(tmp_path, env)
    assert r.returncode == 1, r.stdout + r.stderr
    assert len(alerts(tmp_path)) == 1
    assert len((tmp_path / "calls").read_text().splitlines()) == 3


def test_failed_alert_leaves_merge_unseen_and_retries(tmp_path):
    env = make(tmp_path, alert_result="FAIL")
    r = run(tmp_path, env)
    assert r.returncode == 1, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert KEY in message
    assert KEY not in seen(tmp_path)

    env["ALERT_RESULT"] = "SENT"
    r = run(tmp_path, env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert alerts(tmp_path) == [message, message]
    assert SEEN_KEY in seen(tmp_path)


def test_a_lock_file_that_cannot_be_opened_alerts(tmp_path):
    env = make(tmp_path)
    assert run(tmp_path, env).returncode == 0
    (tmp_path / "alerts").unlink()
    lock, = tmp_path.rglob("break-glass-audit.lock")
    lock.unlink()
    lock.mkdir()
    assert run(tmp_path, env).returncode == 1
    assert "can't open the lock file" in alerts(tmp_path)[0]


def test_seed_marks_merge_seen_without_alerting(tmp_path):
    env = make(tmp_path)
    r = run(tmp_path, env, "--seed")
    assert r.returncode == 0, r.stdout + r.stderr
    assert alerts(tmp_path) == []
    assert SEEN_KEY in seen(tmp_path)


def token_env(tmp_path, config):
    env = make(tmp_path)
    pathlib.Path(env["QF_ONBOARD_CONFIG"]).write_text(config)
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text('[credential]\n    helper = "!echo username=test && echo password=from-helper; :"\n')
    env.update(GITEA_TOKEN="", GIT_CONFIG_GLOBAL=str(gitconfig), GIT_CONFIG_NOSYSTEM="1")
    return env


def test_drift_token_in_audit_environment_only(tmp_path):
    token = tmp_path / "token"
    token.write_text("from-file")
    env = token_env(tmp_path, f'drift_token = "{token}"')
    env["EXPECTED_TOKEN"] = "from-file"
    r = run(tmp_path, env)
    assert r.returncode == 0, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert "from-file" not in r.stdout + r.stderr + message
    for argv in tmp_path.glob("audit-argv-*"):
        assert "from-file" not in argv.read_text()


@pytest.mark.parametrize("case, reason", [
    ("missing", "no Gitea token: the drift_token file is missing"),
    ("empty", "no Gitea token: the drift_token file is empty"),
    ("invalid", "invalid drift_token configuration"),
])
def test_bad_drift_token_alerts_before_audit(tmp_path, case, reason):
    token = tmp_path / "token"
    if case == "empty":
        token.touch()
    env = token_env(tmp_path, "[" if case == "invalid" else f'drift_token = "{token}"')
    r = run(tmp_path, env)
    assert r.returncode == 1
    message, = alerts(tmp_path)
    assert reason in message
    assert not list(tmp_path.glob("audit-argv-*"))


def test_absent_drift_token_uses_git_helper(tmp_path):
    env = token_env(tmp_path, "other = true")
    env["EXPECTED_TOKEN"] = "from-helper"
    assert run(tmp_path, env).returncode == 0


def test_missing_gitea_token_alerts_failure(tmp_path):
    env = make(tmp_path)
    env.update(
        GITEA_TOKEN="",
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_CONFIG_NOSYSTEM="1",
        QF_AUDIT_GITEA="http://127.0.0.1:9",
    )
    r = run(tmp_path, env)
    assert r.returncode == 1, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert "no Gitea token" in message
    assert not list(tmp_path.glob("audit-argv-*"))


def test_bad_argument_exits_with_usage_error(tmp_path):
    r = run(tmp_path, make(tmp_path), "--bad")
    assert r.returncode == 2, r.stdout + r.stderr


def test_audit_receives_lookback_date_and_default_repos(tmp_path):
    env = make(tmp_path, flagged=[])
    days = 3
    env["QF_AUDIT_DAYS"] = str(days)
    before = date.today()
    r = run(tmp_path, env)
    after = date.today()
    assert r.returncode == 0, r.stdout + r.stderr
    argv = (tmp_path / "audit-argv-bill").read_text().split("\0")[:-1]
    assert argv[argv.index("--since") + 1] in {
        (today - timedelta(days=days)).isoformat() for today in (before, after)
    }
    # bill's repos come from the shipped config (a test window may add one, e.g. AT7-B's qf-at7b-canary).
    bill_line = next(line.split() for line in (REPO / "config/qf-audit-repos.txt").read_text().splitlines()
                     if line.startswith("bill "))
    assert argv[argv.index("--repos") + 1] == bill_line[1]
    assert {"Uncle-J-s-Refinery", "spore"} <= set(bill_line[1].split(","))

    canary = (tmp_path / "audit-argv-qf-canary").read_text().split("\0")[:-1]
    assert canary[:6] == [
        "--owner", "qf-canary", "--repos", "qf-restore-canary,qf-a2-canary-gates",
        "--since", argv[argv.index("--since") + 1],
    ]
    assert canary[8:] == [
        "--scoped-required", "qf-canary=qf-canary/qf-a2-canary-gates: QF gate / *",
    ]


def test_audit_reads_third_owner_from_repo_config(tmp_path):
    config = tmp_path / "audit repos.txt"
    defaults = (REPO / "config" / "qf-audit-repos.txt").read_text()
    config.write_text(defaults + "\nagent-bot qf-at7b-canary")
    env = make(tmp_path, flagged=[])
    env["QF_AUDIT_REPOS_FILE"] = str(config)
    env["QF_AUDIT_REPOS"] = "spore"

    r = run(tmp_path, env)

    assert r.returncode == 0, r.stdout + r.stderr
    argv = (tmp_path / "audit-argv-agent-bot").read_text().split("\0")[:-1]
    assert argv[:4] == ["--owner", "agent-bot", "--repos", "qf-at7b-canary"]
    assert "--scoped-required" not in argv
    bill = (tmp_path / "audit-argv-bill").read_text().split("\0")[:-1]
    assert bill[bill.index("--repos") + 1] == "spore"


def test_missing_repo_config_alerts_failure(tmp_path):
    env = make(tmp_path, flagged=[])
    env["QF_AUDIT_REPOS_FILE"] = str(tmp_path / "missing.txt")

    r = run(tmp_path, env)

    assert r.returncode == 1, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert "FAILED" in message and "can't read repo config" in message


def test_comment_only_repo_config_alerts_failure(tmp_path):
    config = tmp_path / "audit-repos.txt"
    config.write_text("# No owners\n\n  # Indented comment\n")
    env = make(tmp_path, flagged=[])
    env["QF_AUDIT_REPOS_FILE"] = str(config)

    r = run(tmp_path, env)

    assert r.returncode == 1, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert "FAILED" in message and "no owners" in message


def test_duplicate_owner_alerts_failure_before_any_audit(tmp_path):
    # Each owner's results land in work/<owner>.json, so a second line for one owner would overwrite the first.
    config = tmp_path / "audit-repos.txt"
    config.write_text("bill Uncle-J-s-Refinery\nagent-bot qf-at7b-canary\nbill spore\n")
    env = make(tmp_path, flagged=[])
    env["QF_AUDIT_REPOS_FILE"] = str(config)

    r = run(tmp_path, env)

    assert r.returncode == 1, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert "FAILED" in message and "duplicate owner bill" in message and "line 3" in message
    assert not (tmp_path / "audit-argv-bill").exists()


def test_malformed_repo_config_alerts_failure(tmp_path):
    config = tmp_path / "audit-repos.txt"
    config.write_text("# Missing repo list\nagent-bot\n")
    env = make(tmp_path, flagged=[])
    env["QF_AUDIT_REPOS_FILE"] = str(config)

    r = run(tmp_path, env)

    assert r.returncode == 1, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert "FAILED" in message and "malformed repo config" in message and "line 2" in message


def test_both_orgs_share_alert_and_seen_list(tmp_path):
    canary_repo = "qf-canary/qf-a2-canary-gates"
    env = make(tmp_path, canary_flagged=[{**FLAGGED[0], "repo": canary_repo}])
    r = run(tmp_path, env)
    assert r.returncode == 0, r.stdout + r.stderr
    message, = alerts(tmp_path)
    assert KEY in message and f"{canary_repo}#5" in message
    assert seen(tmp_path) == [SEEN_KEY, json.dumps([canary_repo, 5, "sha5", "break_glass_record"])]


def test_install_cron_adds_tagged_line_once_and_keeps_other_jobs(tmp_path):
    # A stub crontab on PATH: `crontab -l` prints the stored table, `crontab -` replaces it.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    table = tmp_path / "crontab.txt"
    table.write_text("0 7 * * * other job # keep\n")
    stub = bin_dir / "crontab"
    stub.write_text(f"""#!/bin/bash
if [ "$1" = -l ]; then cat {table}; elif [ "$1" = - ]; then cat > {table}; else exit 99; fi
""")
    stub.chmod(0o755)
    env = make(tmp_path)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    first = run(tmp_path, env, "--install-cron")
    assert first.returncode == 0, first.stdout + first.stderr
    lines = table.read_text().splitlines()
    assert lines[0] == "0 7 * * * other job # keep"
    assert len(lines) == 2 and lines[1].endswith("# qf-break-glass-audit")
    assert "scripts/qf-break-glass-audit.sh >> " in lines[1]
    second = run(tmp_path, env, "--install-cron")
    assert second.returncode == 0 and "already present" in second.stdout
    assert table.read_text().splitlines() == lines
    assert not (tmp_path / "alerts").exists()


def test_seed_deduplicates_only_the_kinds_seen_and_does_not_write_acks(tmp_path):
    env = make(tmp_path)
    acks = tmp_path / "custom acks.jsonl"
    env["QF_AUDIT_ACKS"] = str(acks)
    assert run(tmp_path, env, "--seed").returncode == 0
    argv = (tmp_path / "audit-argv-bill").read_text().split("\0")[:-1]
    assert argv[-2:] == ["--acks", str(acks)]
    assert seen(tmp_path) == [SEEN_KEY]
    assert not acks.exists()
    coverage = {"kind": "incomplete coverage", "message": "incomplete coverage: changed-file listing"}
    env["AUDIT_JSON"] = json.dumps([
        {**FLAGGED[0], "findings": [*FLAGGED[0]["findings"], coverage]},
    ])
    assert run(tmp_path, env).returncode == 0
    message, = alerts(tmp_path)
    assert coverage["message"] in message
    assert "break_glass_record" not in message


def test_acknowledged_findings_are_listed_without_alerting(tmp_path):
    entry = {**FLAGGED[0], "acknowledged": FLAGGED[0]["findings"], "findings": []}
    result = run(tmp_path, make(tmp_path, flagged=[entry]))
    assert result.returncode == 0
    assert f"{KEY} merged" in result.stdout and "acknowledged break_glass_record" in result.stdout
    assert alerts(tmp_path) == []
    assert seen(tmp_path) == []


def test_legacy_seen_key_cannot_suppress_new_kinds(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "break-glass-audit-seen.txt").write_text(KEY + "\n")
    assert run(tmp_path, make(tmp_path)).returncode == 0
    assert "break_glass_record" in alerts(tmp_path)[0]
