"""Tests for features/antigravity/install_hooks.py (agy file-guard hook installer)."""
import json
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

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


def test_installed_command_runs_through_bash(tmp_path):
    if shutil.which("python3") is None:
        pytest.skip("python3 is unavailable on PATH")
    config = tmp_path / "user's config"
    ih.install(config)
    data = json.loads((config / "hooks.json").read_text())
    command = data[ih.HOOK_NAME]["PreToolUse"][0]["hooks"][0]["command"]
    for path, decision in (("/tmp/x/.env", "deny"), ("/tmp/x/ok.txt", "allow")):
        payload = {"hookEventName": "PreToolUse", "cwd": "/tmp",
                   "toolCall": {"name": "read_file", "args": {"Path": path}}}
        result = subprocess.run(["bash", "-c", command], input=json.dumps(payload),
                                text=True, capture_output=True, check=True)
        assert json.loads(result.stdout)["decision"] == decision


def test_relative_config_dir_is_resolved_from_cwd(tmp_path):
    subprocess.run([sys.executable, str(ANTI / "install_hooks.py"), "--config-dir", "config"],
                   cwd=tmp_path, check=True)
    config = tmp_path / "config"
    data = json.loads((config / "hooks.json").read_text())
    command = data[ih.HOOK_NAME]["PreToolUse"][0]["hooks"][0]["command"]
    guard = config / ih.HOOK_NAME
    assert shlex.split(command) == [
        "python3", str(guard / "agy_file_guard.py"), "--permissions", str(guard / "permissions.json"),
    ]


@pytest.mark.parametrize("policy", ["{", '{"deny": ["read_file(**/*.secret)"]}'])
def test_broken_source_policy_leaves_existing_install_untouched(tmp_path, policy):
    config = tmp_path / "config"
    ih.install(config)
    before = _snapshot(config)
    source = tmp_path / "source"
    source.mkdir()
    guard = (ANTI / "agy_file_guard.py").read_bytes()
    (source / "agy_file_guard.py").write_bytes(guard + b"\n# Updated source\n")
    (source / "permissions.json").write_text(policy)
    with pytest.raises(ValueError, match="Source guard validation failed"):
        ih.install(config, source)
    assert _snapshot(config) == before


def test_broken_source_guard_cli_leaves_existing_install_untouched(tmp_path):
    config = tmp_path / "config"
    ih.install(config)
    before = _snapshot(config)
    source = tmp_path / "source"
    source.mkdir()
    guard = (ANTI / "agy_file_guard.py").read_bytes()
    broken_guard = guard.replace(b"raise SystemExit(main())", b"raise SystemExit(3)")
    assert broken_guard != guard
    (source / "agy_file_guard.py").write_bytes(broken_guard)
    shutil.copyfile(ANTI / "permissions.json", source / "permissions.json")
    with pytest.raises(ValueError, match="Source guard validation failed"):
        ih.install(config, source)
    assert _snapshot(config) == before


def test_keeps_other_hooks_and_backs_up(tmp_path):
    other = {"someone-else": {"PreToolUse": [{"matcher": "x", "hooks": []}]}}
    (tmp_path / "hooks.json").write_text(json.dumps(other))
    ih.install(tmp_path)
    data = json.loads((tmp_path / "hooks.json").read_text())
    assert data["someone-else"] == other["someone-else"]
    assert ih.HOOK_NAME in data
    assert json.loads((tmp_path / "hooks.json.bak").read_text()) == other


@pytest.mark.parametrize("mode", [None, 0o600, 0o640])
def test_hooks_and_backup_modes(tmp_path, mode):
    hooks = tmp_path / "hooks.json"
    backup = tmp_path / "hooks.json.bak"
    if mode is not None:
        hooks.write_text("{}")
        hooks.chmod(mode)
        backup.write_text("{}")
        backup.chmod(0o644)
    ih.install(tmp_path)
    assert stat.S_IMODE(hooks.stat().st_mode) == (0o600 if mode is None else mode)
    if mode is not None:
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
        assert backup.read_text() == "{}"


@pytest.mark.parametrize("args", [[], ["--uninstall"]])
@pytest.mark.parametrize("foreign_group", [None, {"PreToolUse": [
    {"hooks": [{"command": "python3 agy_file_guard.py"}, {"command": "foreign-hook"}]},
]}, {"PreToolUse": [
    {"matcher": "x", "hooks": [{"type": "command", "command": "echo agy_file_guard.py"}]},
]}])
def test_foreign_group_is_refused_without_changes(tmp_path, capsys, args, foreign_group):
    ih.install(tmp_path)
    (tmp_path / "hooks.json").write_text(json.dumps({ih.HOOK_NAME: foreign_group}))
    before = _snapshot(tmp_path)
    assert ih.main(["--config-dir", str(tmp_path), *args]) == 1
    assert "foreign 'refinery-file-guard' group" in capsys.readouterr().err
    assert _snapshot(tmp_path) == before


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
