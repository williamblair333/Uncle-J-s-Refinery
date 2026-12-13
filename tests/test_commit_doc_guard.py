"""Commit guard decisions when the documentation check fails."""
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import commit_doc_guard as cdg  # noqa: E402


@pytest.fixture
def broken_guard(monkeypatch, capsys):
    def fail(*args):
        raise subprocess.TimeoutExpired("git -C /private/repo", 10)

    monkeypatch.setattr(cdg, "decide", fail)
    monkeypatch.delenv("COMMIT_DOC_GUARD_FAIL_OPEN", raising=False)

    def run(command):
        payload = json.dumps({"tool_input": {"command": command}})
        monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
        assert cdg.main() == 0
        return capsys.readouterr()

    return run


@pytest.mark.parametrize("command", ["git commit -m x", "git -C repo commit -m x"])
def test_commit_error_denies_without_exception_details(broken_guard, command):
    result = broken_guard(command)
    assert result.err == ""
    assert json.loads(result.out) == {"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": (
            "commit_doc_guard hit an internal error (TimeoutExpired); the commit wasn't "
            "checked, so it's blocked. Retry the commit; if the guard itself is broken, "
            "set COMMIT_DOC_GUARD_FAIL_OPEN=1 for that one command.")}}


def test_non_commit_error_allows_silently(broken_guard):
    result = broken_guard("ls")
    assert result.out == result.err == ""


def test_commit_error_override_warns(broken_guard, monkeypatch):
    monkeypatch.setenv("COMMIT_DOC_GUARD_FAIL_OPEN", "1")
    result = broken_guard("git commit -m x")
    assert result.out == ""
    assert result.err == ("commit_doc_guard: internal error (TimeoutExpired), "
                          "allowed by COMMIT_DOC_GUARD_FAIL_OPEN\n")


def test_normal_commit_missing_docs_still_denied(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".session-end.yml").write_text("mandatory: [CHANGELOG.md]\n")
    (tmp_path / "code.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "code.py"], cwd=tmp_path, check=True)
    monkeypatch.setenv("COMMIT_DOC_GUARD_ROOT", str(tmp_path))
    monkeypatch.setenv("COMMIT_DOC_GUARD_FAIL_OPEN", "1")
    payload = {"tool_input": {"command": "git commit -m x"}, "cwd": str(tmp_path)}
    result = subprocess.run([sys.executable, str(SCRIPTS / "commit_doc_guard.py")],
                            input=json.dumps(payload), text=True, capture_output=True, check=True)
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "missing docs: CHANGELOG.md" in decision["permissionDecisionReason"]
    assert result.stderr == ""
