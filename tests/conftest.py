"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def _private_agy_pace(tmp_path, monkeypatch):
    # The delegate server paces real agy starts through one file that every session shares
    # (state/agy-pace.json). Tests get their own file and no gap, so they neither sleep nor use up
    # the live hourly cap. tests/test_delegate.py's pace fixture sets its own gap on top.
    monkeypatch.setenv("DELEGATE_PACE_FILE", str(tmp_path / "agy-pace.json"))
    monkeypatch.setenv("AGY_PACE_MIN_GAP_S", "0")


@pytest.fixture(autouse=True)
def _private_agy_logs(tmp_path_factory, monkeypatch):
    # A failed fake agy call copies "its" CLI log: without this, the newest real agy log on the host
    # lands in the repo's state/agy-logs and in the result (11-30). Tests that check the copy set
    # their own folders on top. A separate temp dir: tests that check tmp_path stays empty exist.
    logs = tmp_path_factory.mktemp("agy-logs")
    (logs / "src").mkdir()
    monkeypatch.setenv("DELEGATE_AGY_LOG_SRC", str(logs / "src"))
    monkeypatch.setenv("DELEGATE_AGY_LOG_DIR", str(logs / "copies"))
