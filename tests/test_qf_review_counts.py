import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import time

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "qf_review_counts.py"
spec = importlib.util.spec_from_file_location("qf_review_counts", SCRIPT)
counts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(counts)

NOW = 1735862400  # 2025-01-03 00:00 UTC
DAY = 86400


def entry(ts, gate="design", reviewer="local", **extra):
    row = dict(ts=ts, gate=gate, reviewer=reviewer, **extra)
    return (json.dumps(row) + "\n").encode()


@pytest.fixture
def paths(tmp_path):
    return tmp_path / "ledger", tmp_path / "counts"


def run_cli(paths, *args):
    return subprocess.run(
        ["python3", "-I", SCRIPT, *paths, *args], capture_output=True, text=True
    )


def test_exact_utc_counts():
    lines = [
        entry(NOW - DAY - 1),
        entry(NOW - DAY - 1),
        entry(NOW - DAY, "adversarial", "cloud"),
        entry(NOW - 1, "design", "cloud"),
        entry(NOW, "adversarial", "local"),
    ]
    assert counts.summarize(lines, NOW, 3)["days"] == {
        "2025-01-01": {
            "design": {"local": 2, "cloud": 0},
            "adversarial": {"local": 0, "cloud": 0},
        },
        "2025-01-02": {
            "design": {"local": 0, "cloud": 1},
            "adversarial": {"local": 0, "cloud": 1},
        },
        "2025-01-03": {
            "design": {"local": 0, "cloud": 0},
            "adversarial": {"local": 1, "cloud": 0},
        },
    }


def test_time_limits_are_inclusive():
    lines = [entry(NOW + offset) for offset in (-DAY - 1, -DAY, 300, 301)]
    result = counts.summarize(lines, NOW, 1)
    assert result["unreadable_lines"] == 0
    assert {day: gates["design"]["local"] for day, gates in result["days"].items()} == {
        "2025-01-02": 1,
        "2025-01-03": 1,
    }


@pytest.mark.parametrize("bad", [
    b"{broken\n",
    b'{"ts":1735862400,"gate":"design"}\n',
    entry(NOW, "unknown"),
    entry(float("nan")),
    b"\xff\n",
])
def test_unreadable_lines(bad):
    result = counts.summarize([b"\n", bad, b"  \t\n", bad], NOW, 1)
    assert result["unreadable_lines"] == 2
    assert result["days"] == {}


def test_private_fields_stay_in_ledger(paths):
    ledger, out = paths
    private = dict(repo="secret-repo-xyz", pr=98765, head="deadbeefcafe", model="model-zzz")
    now = time.time()
    ledger.write_bytes(entry(now, **private) + entry(now - 2 * DAY, **private))
    proc = run_cli(paths, "--days", "1")
    assert proc.returncode == 0, proc.stderr
    raw = out.read_text()
    data = json.loads(raw)
    assert data["ledger_present"] is True
    assert sum(day["design"]["local"] for day in data["days"].values()) == 1
    for value in private.values():
        assert str(value) not in raw


def test_missing_ledger(paths):
    _, out = paths
    proc = run_cli(paths)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(out.read_bytes())
    assert data["ledger_present"] is False
    assert data["days"] == {}


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read mode 000 files")
def test_unreadable_ledger(paths):
    ledger, out = paths
    ledger.touch()
    ledger.chmod(0)
    proc = run_cli(paths)
    assert proc.returncode == 1
    assert "FAIL" in proc.stderr
    assert not out.exists()


def test_replaces_output_whole(paths, tmp_path):
    ledger, out = paths
    ledger.touch()
    out.write_text("old contents")
    out.chmod(0o600)
    old = tmp_path / "original"
    os.link(out, old)
    proc = run_cli(paths)
    assert proc.returncode == 0, proc.stderr
    assert old.read_text() == "old contents"
    assert json.loads(out.read_bytes())["days"] == {}
    assert stat.S_IMODE(out.stat().st_mode) == 0o644
    assert not list(tmp_path.glob(".counts-*"))


@pytest.mark.parametrize("days", ["0", "400"])
def test_invalid_days(paths, days):
    assert run_cli(paths, "--days", days).returncode == 2
