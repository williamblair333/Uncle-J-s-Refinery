"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def _private_agy_pace(tmp_path, monkeypatch):
    # The delegate server paces real agy starts through one file that every session shares
    # (state/agy-pace.json). Tests get their own file and no gap, so they neither sleep nor use up
    # the live hourly cap. tests/test_delegate.py's pace fixture sets its own gap on top.
    monkeypatch.setenv("DELEGATE_PACE_FILE", str(tmp_path / "agy-pace.json"))
    monkeypatch.setenv("AGY_PACE_MIN_GAP_S", "0")
