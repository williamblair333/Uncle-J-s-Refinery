"""The gate tests must pass when vendored into a consumer repo (.quality/gates/), not only inside Refinery (f28)."""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATES = ROOT / "docs" / "quality-framework" / "gates"
TEST = "SecretScanTests::test_existing_break_glass_fixtures_are_clean"


def run(gates_dir):
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", f"{gates_dir / 'test_gates.py'}::{TEST}"],
        capture_output=True, text=True, timeout=120,
    )


def test_runs_and_passes_inside_refinery():
    result = run(GATES)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout and "skipped" not in result.stdout


def test_skips_with_reason_in_a_consumer_layout(tmp_path):
    consumer = tmp_path / ".quality" / "gates"
    shutil.copytree(GATES, consumer, ignore=shutil.ignore_patterns("__pycache__"))
    result = run(consumer)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 skipped" in result.stdout
    assert "Refinery-only fixture test_break_glass.py absent" in result.stdout
