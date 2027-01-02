from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tests.test_qf_weekly_digest import fake_alert, write_log


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
NOW = datetime(2026, 11, 29, 12)
CANARY = "PRIVATE_CANARY_a92"


@pytest.fixture
def sandbox(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    calls, env = fake_alert((tmp_path, home, None))
    env.update(QF_RL_ROOT=str(tmp_path), QF_RL_HOME=str(home),
               QF_RL_ALERT=env["QF_DIGEST_ALERT"], QF_RL_NOW=str(NOW.timestamp()))
    return state, calls, env


def run(sandbox, *args, script="qf_rate_limits.py"):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], env=sandbox[2],
                          capture_output=True, text=True, timeout=15)


def delegate(state, backend, successes, failures, *, error=CANARY, baseline=20):
    current = NOW - timedelta(days=1)
    prior = NOW - timedelta(days=8)
    rows = [
        dict(ts=(current + timedelta(seconds=i)).timestamp(), backend=backend, ok=ok,
             error=error, project=CANARY)
        for i, ok in enumerate([True] * successes + [False] * failures)
    ]
    rows.extend(dict(ts=prior.timestamp(), backend=backend, ok=True) for _ in range(baseline))
    write_log(state / "delegate.jsonl", reversed(rows))


def hooks(state, current, prior, status="BLOCKED"):
    lines = []
    for week, count in enumerate([current, *prior]):
        stamp = NOW - timedelta(days=week * 7 + 1)
        kind = status if week else "BLOCKED"
        lines.extend([f"{stamp:%Y-%m-%d %H:%M:%S} {kind} test-guard "
                      f"cmd={CANARY} session={CANARY}\n"] * count)
    (state / "hook-blocks.log").write_text("".join(lines))


def outcomes(state, prompts, corrections):
    write_log(state / "self-check-outcomes.jsonl", [
        dict(date=(NOW - timedelta(days=age)).date().isoformat(), prompts=n,
             corrections=c, nothing=n - c, unclear=0)
        for age, n, c in [(1, prompts, corrections), (8, 100, 20)]
    ])


def snapshot(state):
    return json.loads((state / "qf-rate-limits/latest.json").read_text())["limits"]


@pytest.mark.parametrize(("limit", "values", "crossed"), [
    ("L1", (16, 4, 20), True),
    ("L1", (17, 3, 20), False),
    ("L1", (1, 18, 20), False),
    ("L1", (17, 3, 0), True),
    ("L2", (0, 5), True),
    ("L2", (0, 4), False),
    ("L3", (50, [25, 25, 25, 200]), True),
    ("L3", (49, [25] * 4), False),
    ("L3", (50, [4] * 4), False),
    ("L3", (50, [26] * 4), False),
    ("L4", (0, [10] * 4), True),
    ("L4", (1, [10] * 4), False),
    ("L4", (0, [9] * 4), False),
    ("L5", (60, 21), True),
    ("L5", (60, 20), False),
    ("L5", (49, 40), False),
])
def test_thresholds(sandbox, limit, values, crossed):
    state, calls, _ = sandbox
    if limit == "L1":
        successes, failures, baseline = values
        delegate(state, "agy" if baseline else "codex", successes, failures, baseline=baseline)
    elif limit == "L2":
        delegate(state, "agy", *values, error="status ERROR")
    elif limit in {"L3", "L4"}:
        hooks(state, *values, status="ALLOWED" if limit == "L4" else "BLOCKED")
    else:
        outcomes(state, *values)
    result = run(sandbox)
    assert result.returncode == 0, result.stderr
    row = next(row for row in snapshot(state) if row["limit"] == limit)
    assert row["crossed"] is crossed
    assert calls.exists() == (crossed and limit in {"L2", "L4"})


def test_paging_dedupe_and_w48_regression(sandbox):
    state, calls, env = sandbox
    delegate(state, "agy", 0, 94, error="status ERROR")
    hooks(state, 0, [10] * 4, status="ALLOWED")
    assert run(sandbox).returncode == 0
    second = run(sandbox)
    assert second.returncode == 0 and not second.stdout
    messages = [json.loads(line)[0] for line in calls.read_text().splitlines()]
    assert len(messages) == 2 and all(len(message) <= 300 for message in messages)
    assert "L2: agy 94 consecutive status ERROR (threshold 5). Log: state/delegate.jsonl" in messages[0]
    assert "L4: test-guard 0 events in 7 days (prior weekly median 10). Log: state/hook-blocks.log" in messages[1]
    assert (state / "qf-rate-limits-sent.txt").read_text().splitlines() == [
        "2026-W48 L2 agy", "2026-W48 L4 test-guard",
    ]
    env["QF_RL_NOW"] = str((NOW + timedelta(days=1)).timestamp())
    assert run(sandbox).returncode == 0
    assert len(calls.read_text().splitlines()) == 4


def test_l2_orders_calls_and_resets_on_other_errors(sandbox):
    state, calls, _ = sandbox
    write_log(state / "delegate.jsonl", [
        dict(ts=NOW.timestamp() - 100 + i, backend="agy", ok=False,
             error=CANARY if i == 4 else "status ERROR")
        for i in (4, 8, 7, 6, 5, 3, 2, 1, 0)
    ])
    assert run(sandbox).returncode == 0
    assert next(row for row in snapshot(state) if row["limit"] == "L2")["current"] == 4
    assert not calls.exists()


def test_backlog_only_and_classifier_marker(sandbox):
    state, calls, _ = sandbox
    delegate(state, "agy", 16, 4)
    hooks(state, 50, [25] * 4)
    outcomes(state, 60, 21)
    for _ in range(2):
        assert run(sandbox).returncode == 0
    assert not calls.exists()
    backlog = state / "qf-rate-limits-backlog.md"
    lines = backlog.read_text().splitlines()
    assert len(lines) == 3
    for line, label in zip(lines, ("L1 agy", "L3 test-guard", "L5 self-check")):
        assert line.startswith(f"- [ ] 2026-W48 {label}: ") and " (source: state/" in line
    assert "unvalidated classifier" in lines[-1]
    backlog.write_text(backlog.read_text().replace("[ ]", "[x]"))
    (state / "self-check-classifier-validated").touch()
    assert run(sandbox).returncode == 0
    assert "unvalidated classifier" not in run(sandbox, "--check").stdout
    assert len(backlog.read_text().splitlines()) == 3


def test_check_is_read_only_and_missing_feeds_are_na(sandbox):
    state, calls, _ = sandbox
    result = run(sandbox, "--check")
    assert result.returncode == 0 and result.stdout.count("N/A (no data)") == 5
    assert not list(state.iterdir()) and not calls.exists()


@pytest.mark.parametrize("feed", ["delegate.jsonl", "hook-blocks.log", "self-check-outcomes.jsonl"])
def test_corrupt_feed(sandbox, feed):
    state, calls, _ = sandbox
    (state / feed).write_text(CANARY + "\n")
    checked = run(sandbox, "--check")
    assert checked.returncode == 1 and not calls.exists()
    result = run(sandbox)
    assert result.returncode == 1
    assert json.loads(calls.read_text()) == [f"QF rate limits FAILED: {feed}"]
    assert not (state / "qf-rate-limits/latest.json").exists()
    assert CANARY not in checked.stderr + result.stderr


def test_alert_failure_leaves_no_marker(sandbox):
    state, _, env = sandbox
    _, alert_env = fake_alert((state.parent, None, None), status="FAIL")
    env["QF_RL_ALERT"] = alert_env["QF_DIGEST_ALERT"]
    delegate(state, "agy", 0, 5, error="status ERROR")
    assert run(sandbox).returncode == 1
    assert not (state / "qf-rate-limits-sent.txt").exists()
    assert (state / "qf-rate-limits/latest.json").exists()


def test_a_warning_beside_sent_is_still_sent(sandbox):
    state, _, env = sandbox
    _, alert_env = fake_alert((state.parent, None, None), status="a warning\nSENT")
    env["QF_RL_ALERT"] = alert_env["QF_DIGEST_ALERT"]
    delegate(state, "agy", 0, 5, error="status ERROR")
    assert run(sandbox).returncode == 0
    assert (state / "qf-rate-limits-sent.txt").exists()


def test_a_run_that_cannot_write_alerts(sandbox):
    state, calls, _ = sandbox
    (state / "qf-rate-limits").write_text("a file where the folder belongs")
    assert run(sandbox).returncode == 1
    assert json.loads(calls.read_text()) == ["QF rate limits FAILED: FileExistsError"]


def test_recovered_streak_does_not_page(sandbox):
    """2026-11-29: 16 status ERRORs in a row, then agy recovered. Six days later that needs no action."""
    state, calls, _ = sandbox
    delegate(state, "agy", 0, 16, error="status ERROR")
    with (state / "delegate.jsonl").open("a") as feed:
        feed.write(json.dumps(dict(ts=NOW.timestamp(), backend="agy", ok=True)) + "\n")
    assert run(sandbox).returncode == 0
    assert not calls.exists() or "L2" not in calls.read_text()
    latest = json.loads((state / "qf-rate-limits/latest.json").read_text())
    l2 = next(r for r in latest["limits"] if r["limit"] == "L2" and r["name"] == "agy")
    assert l2["current"] == 0 and l2["longest_in_7_days"] == 16 and not l2["crossed"]


def test_rotated_hook_archive_counts_toward_the_baseline(sandbox):
    """hook-blocks.log rotates at 1 MB; prior weeks living in hook-blocks.log.YYYYMMDD must still count."""
    state, _, _ = sandbox
    hooks(state, 60, [25] * 4)
    lines = (state / "hook-blocks.log").read_text().splitlines(keepends=True)
    current = [l for l in lines if l.startswith(f"{NOW - timedelta(days=1):%Y-%m-%d}")]
    (state / "hook-blocks.log.20261119").write_text("".join(l for l in lines if l not in current))
    (state / "hook-blocks.log").write_text("".join(current))
    out = run(sandbox, "--check").stdout
    assert "60 blocks in 7 days (prior weekly median 25)" in out     # not median 0
    assert "| L3 | test-guard |" in out and "yes" in out               # 60 >= 2 x 25 and >= 50


def test_privacy(sandbox):
    state, calls, env = sandbox
    delegate(state, "agy", 15, 5, error="status ERROR")
    with (state / "delegate.jsonl").open("a") as feed:
        # Before the status-ERROR streak (which sits at NOW - 1 day), so the streak is still trailing and pages.
        feed.write(json.dumps(dict(ts=(NOW - timedelta(days=2)).timestamp(), backend="agy", ok=False,
                                   error=CANARY)) + "\n")
    hooks(state, 50, [25] * 4)
    transcript = Path(env["QF_RL_HOME"]) / ".claude/projects" / CANARY / f"{CANARY}.jsonl"
    write_log(transcript, [
        dict(type="user", timestamp=NOW.isoformat(),
             message=dict(content=f"Self-check before stopping {CANARY}")),
        dict(type="assistant", message=dict(content=f"Correction {CANARY}")),
    ])
    when = NOW.timestamp()
    os.utime(transcript, (when, when))
    scans = run(sandbox, script="self_check_outcomes.py")
    checked = run(sandbox, "--check")
    result = run(sandbox)
    assert scans.returncode == checked.returncode == result.returncode == 0
    for output in (scans, checked, result):
        assert CANARY not in output.stdout + output.stderr
    for path in (calls, state / "qf-rate-limits/latest.json", state / "qf-rate-limits-backlog.md",
                 state / "qf-rate-limits-sent.txt", state / "self-check-outcomes.jsonl"):
        assert CANARY not in path.read_text()


def test_print_cron(sandbox):
    state, calls, _ = sandbox
    result = run(sandbox, "--print-cron")
    assert result.returncode == 0
    assert result.stdout.startswith("20 6 * * * ") and result.stdout.endswith("# qf-rate-limits\n")
    assert not list(state.iterdir()) and not calls.exists()
