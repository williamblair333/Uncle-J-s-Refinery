"""Tests for features/antigravity/install_hooks.py (agy file-guard hook installer)."""
import json
import shlex
import subprocess
import sys
from pathlib import Path

ANTI = Path(__file__).resolve().parents[1] / "features" / "antigravity"
sys.path.insert(0, str(ANTI))
import install_hooks as ih  # noqa: E402


def _snapshot(d: Path) -> dict:
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def test_install_copies_guard_and_policy_byte_identical(tmp_path):
    ih.install(tmp_path)
    for name in ih.FILES:
        assert (tmp_path / ih.HOOK_NAME / name).read_bytes() == (ANTI / name).read_bytes()


def test_hook_entry_points_at_the_copy_not_the_repo(tmp_path):
    ih.install(tmp_path)
    data = json.loads((tmp_path / "hooks.json").read_text())
    group = data[ih.HOOK_NAME]["PreToolUse"][0]
    assert group["matcher"] == "read_file|write_file|edit_file|run_command"
    hook = group["hooks"][0]
    assert hook["type"] == "command" and hook["timeout"] == 5
    argv = shlex.split(hook["command"])
    assert argv[0] == "python3"
    assert Path(argv[1]) == tmp_path / ih.HOOK_NAME / "agy_file_guard.py"
    assert argv[2:] == ["--permissions", str(tmp_path / ih.HOOK_NAME / "permissions.json")]
    assert str(ANTI) not in hook["command"]


def test_installed_command_runs_and_denies_env(tmp_path):
    ih.install(tmp_path)
    argv = shlex.split(json.loads((tmp_path / "hooks.json").read_text())[ih.HOOK_NAME]["PreToolUse"][0]["hooks"][0]["command"])
    argv[0] = sys.executable
    payload = {"hookEventName": "PreToolUse", "cwd": "/tmp",
               "toolCall": {"name": "read_file", "args": {"Path": "/tmp/x/.env"}}}
    p = subprocess.run(argv, input=json.dumps(payload), text=True, capture_output=True, check=True)
    assert json.loads(p.stdout)["decision"] == "deny"


def test_keeps_other_hooks_and_backs_up(tmp_path):
    other = {"someone-else": {"PreToolUse": [{"matcher": "x", "hooks": []}]}}
    (tmp_path / "hooks.json").write_text(json.dumps(other))
    ih.install(tmp_path)
    data = json.loads((tmp_path / "hooks.json").read_text())
    assert data["someone-else"] == other["someone-else"]
    assert ih.HOOK_NAME in data
    assert json.loads((tmp_path / "hooks.json.bak").read_text()) == other


def test_rerun_is_byte_identical_and_reports_no_change(tmp_path):
    ih.install(tmp_path)
    before = _snapshot(tmp_path)
    assert ih.install(tmp_path) == []
    assert _snapshot(tmp_path) == before


def test_uninstall_removes_only_ours(tmp_path):
    (tmp_path / "hooks.json").write_text(json.dumps({"keep": {"PreToolUse": []}}))
    ih.install(tmp_path)
    ih.uninstall(tmp_path)
    assert json.loads((tmp_path / "hooks.json").read_text()) == {"keep": {"PreToolUse": []}}
    assert not (tmp_path / ih.HOOK_NAME).exists()
    assert ih.uninstall(tmp_path) == []


def test_install_sh_runs_the_installer():
    assert '"$HERE/install_hooks.py"' in (ANTI / "install.sh").read_text()
