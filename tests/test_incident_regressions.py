"""Local reproductions of operational failures recorded in HANDOFF."""
import json
import subprocess
from pathlib import Path

import pytest

from scripts.delegate import brief_lint

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="brief_lint treats literal flashcard paths as read requests",
)
def test_flashcard_paths_are_not_read_requests(tmp_path, monkeypatch):
    host_paths = {"/etc/modprobe.d", "/proc/cmdline"}
    monkeypatch.setattr(brief_lint.os.path, "exists", lambda path: str(path) in host_paths)
    brief = (
        "Write flashcards.md with these literal question texts.\n"
        "```content\n"
        "What belongs in /etc/modprobe.d?\n"
        "What does /proc/cmdline show?\n"
        "```"
    )
    rules = ([], [], [str(tmp_path) + "/"])
    assert brief_lint.lint(brief, str(tmp_path), rules) == []


def test_grep_guard_allows_read_of_installed_dependency(tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
        "UNCLE_J_PROJ_ROOT": str(tmp_path),
    }
    subprocess.run(
        ["git", "init", "-q", "--template="],
        cwd=checkout,
        env=env,
        timeout=10,
        check=True,
    )
    (checkout / ".gitignore").write_text(".venv-memweave/\n", encoding="utf-8")
    module = checkout / ".venv-memweave/lib/python3.11/site-packages/example.py"
    module.parent.mkdir(parents=True)
    module.write_text("VALUE = 1\n", encoding="utf-8")
    payload = {
        "cwd": str(checkout),
        "session_id": "incident-test",
        "tool_input": {"command": f'head -n 1 "{module}"'},
    }
    result = subprocess.run(
        ["bash", str(REPO / "hooks/discipline/grep-guard.sh")],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=checkout,
        env=env,
        timeout=10,
        check=True,
    )
    assert '"deny"' not in result.stdout, result.stdout
