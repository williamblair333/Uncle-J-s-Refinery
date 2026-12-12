import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER = REPO_ROOT / "scripts" / "action_guard_install.py"
HOOK = REPO_ROOT / "hooks" / "guardrails" / "action-guard.py"


@pytest.fixture(autouse=True)
def origin(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_DIR", str(tmp_path / ".git"))
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "remote", "add", "origin", "ssh://git@forge.test:2222/a/b"], check=True)


def _env(tmp_path: Path, claude_dir: Path | None = None) -> dict[str, str]:
    cdir = claude_dir or (tmp_path / "claude")
    return {
        **os.environ, "HOME": str(tmp_path), "CLAUDE_HOME": str(cdir),
        "UJ_GUARD_INSTALL_ALLOW_WORKTREE": "1",
    }


def run_helper(tmp_path: Path, cmd: str, claude_dir: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HELPER), cmd],
        capture_output=True, text=True, timeout=30, cwd=REPO_ROOT,
        env=_env(tmp_path, claude_dir),
    )


def test_install_preserves_settings_and_mode(tmp_path):
    cdir = tmp_path / "claude"
    cdir.mkdir()
    settings = cdir / "settings.json"
    initial = {
        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo other"}]}]},
        "env": {"X": "1"},
    }
    settings.write_text(json.dumps(initial), encoding="utf-8")
    settings.chmod(0o640)

    assert run_helper(tmp_path, "check").stdout.strip() == "missing"
    r = run_helper(tmp_path, "install")
    assert r.returncode == 0
    assert r.stdout.strip() == "installed"

    link = cdir / "hooks" / "guardrails" / "action-guard.py"
    assert link.is_symlink() and link.resolve() == HOOK.resolve()

    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["env"] == {"X": "1"}
    groups = data["hooks"]["PreToolUse"]
    assert len(groups) == 2
    assert groups[0] == initial["hooks"]["PreToolUse"][0]
    assert groups[1]["matcher"] == "*"
    assert len(groups[1]["hooks"]) == 1
    assert groups[1]["hooks"][0]["timeout"] == 10
    assert (settings.stat().st_mode & 0o777) == 0o640


def test_install_twice_idempotent(tmp_path):
    cdir = tmp_path / "claude"
    cdir.mkdir()
    r1 = run_helper(tmp_path, "install")
    assert r1.returncode == 0 and r1.stdout.strip() == "installed"
    first_bytes = (cdir / "settings.json").read_bytes()

    r2 = run_helper(tmp_path, "install")
    assert r2.returncode == 0 and r2.stdout.strip() == "installed"
    assert (cdir / "settings.json").read_bytes() == first_bytes

    data = json.loads(first_bytes)
    hits = [h for g in data["hooks"]["PreToolUse"] for h in g.get("hooks", [])
            if "/guardrails/action-guard.py" in h.get("command", "")]
    assert len(hits) == 1


def test_uninstall_restores_other_settings(tmp_path):
    cdir = tmp_path / "claude"
    cdir.mkdir()
    settings = cdir / "settings.json"
    other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo other"}]}
    before = {"hooks": {"PreToolUse": [other]}, "env": {"X": "1"}}
    settings.write_text(json.dumps(before), encoding="utf-8")
    settings.chmod(0o640)
    assert run_helper(tmp_path, "install").stdout.strip() == "installed"
    hosts = tmp_path / ".config/uj-guards/action-guard-push-hosts"
    assert hosts.exists()

    r = run_helper(tmp_path, "uninstall")
    assert r.returncode == 0 and r.stdout.strip() == "removed"
    assert json.loads(settings.read_text(encoding="utf-8")) == before
    assert (settings.stat().st_mode & 0o777) == 0o640
    assert not (cdir / "hooks/guardrails/action-guard.py").exists()
    assert hosts.exists()  # kept: it's config, not the hook
    assert run_helper(tmp_path, "check").stdout.strip() == "missing"
    again = run_helper(tmp_path, "uninstall")
    assert again.returncode == 0 and again.stdout.strip() == "removed"


def test_uninstall_leaves_regular_file(tmp_path):
    link = tmp_path / "claude/hooks/guardrails/action-guard.py"
    link.parent.mkdir(parents=True)
    link.write_text("mine")
    r = run_helper(tmp_path, "uninstall")
    assert r.returncode == 1 and r.stdout.strip() == "blocked"
    assert link.read_text() == "mine"


def test_install_replaces_stale_marker_command(tmp_path):
    cdir = tmp_path / "claude"
    assert run_helper(tmp_path, "install").returncode == 0
    settings = cdir / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8"))
    groups = data["hooks"]["PreToolUse"]
    expected = groups[0]["hooks"][0].copy()
    groups[0]["hooks"][0]["command"] = "echo /x/guardrails/action-guard.py"
    settings.write_text(json.dumps(data), encoding="utf-8")

    assert run_helper(tmp_path, "check").stdout.strip() == "missing"
    assert run_helper(tmp_path, "install").returncode == 0
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["hooks"]["PreToolUse"] == [{"matcher": "*", "hooks": [expected]}]


def test_install_writes_through_settings_symlink(tmp_path):
    cdir = tmp_path / "claude"
    cdir.mkdir()
    target = tmp_path / "shared-settings.json"
    target.write_text("{}", encoding="utf-8")
    target.chmod(0o640)
    settings = cdir / "settings.json"
    settings.symlink_to("../shared-settings.json")

    assert run_helper(tmp_path, "install").returncode == 0
    assert settings.is_symlink() and settings.resolve() == target
    group, = json.loads(target.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    hook, = group["hooks"]
    link = cdir / "hooks" / "guardrails" / "action-guard.py"
    assert hook["command"].endswith(f"python3 {shlex.quote(str(link))}")
    assert run_helper(tmp_path, "check").stdout.strip() == "installed"
    assert (target.stat().st_mode & 0o777) == 0o640


def test_blocked_regular_file(tmp_path):
    cdir = tmp_path / "claude"
    link = cdir / "hooks" / "guardrails" / "action-guard.py"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.write_text("custom\n", encoding="utf-8")
    settings = cdir / "settings.json"
    settings.write_text("{}\n", encoding="utf-8")

    r_chk = run_helper(tmp_path, "check")
    assert r_chk.returncode == 0 and r_chk.stdout.strip() == "blocked"
    r_ins = run_helper(tmp_path, "install")
    assert r_ins.returncode == 1 and r_ins.stdout.strip() == "blocked"
    assert link.read_text(encoding="utf-8") == "custom\n" and not link.is_symlink()
    assert settings.read_text(encoding="utf-8") == "{}\n"


def test_unreadable_settings_json_array(tmp_path):
    cdir = tmp_path / "claude"
    cdir.mkdir()
    settings = cdir / "settings.json"
    settings.write_text("[]", encoding="utf-8")

    assert run_helper(tmp_path, "check").stdout.strip() == "unreadable"
    r = run_helper(tmp_path, "install")
    assert r.returncode == 1 and r.stdout.strip() == "unreadable"
    assert settings.read_text(encoding="utf-8") == "[]"


def test_unreadable_null_hooks(tmp_path):
    cdir = tmp_path / "claude"
    cdir.mkdir()
    settings = cdir / "settings.json"
    settings.write_text('{"hooks": null}', encoding="utf-8")

    r = run_helper(tmp_path, "check")
    assert r.returncode == 0 and r.stdout.strip() == "unreadable"
    r = run_helper(tmp_path, "install")
    assert r.returncode == 1 and r.stdout.strip() == "unreadable"
    assert settings.read_text(encoding="utf-8") == '{"hooks": null}'
    assert not (cdir / "hooks").exists()


def test_wrong_symlink_repointed(tmp_path):
    cdir = tmp_path / "claude"
    other = tmp_path / "other.py"
    other.write_text("# other\n", encoding="utf-8")
    link = cdir / "hooks" / "guardrails" / "action-guard.py"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(other)

    assert run_helper(tmp_path, "check").stdout.strip() == "missing"
    r = run_helper(tmp_path, "install")
    assert r.returncode == 0 and r.stdout.strip() == "installed"
    assert link.is_symlink() and link.resolve() == HOOK.resolve()
    assert other.read_text(encoding="utf-8") == "# other\n"


def test_entry_present_symlink_deleted(tmp_path):
    cdir = tmp_path / "claude"
    cdir.mkdir()
    assert run_helper(tmp_path, "install").returncode == 0
    link = cdir / "hooks" / "guardrails" / "action-guard.py"
    link.unlink()

    assert run_helper(tmp_path, "check").stdout.strip() == "missing"
    r = run_helper(tmp_path, "install")
    assert r.returncode == 0 and r.stdout.strip() == "installed"
    assert link.is_symlink() and link.resolve() == HOOK.resolve()
    data = json.loads((cdir / "settings.json").read_text(encoding="utf-8"))
    assert len(data["hooks"]["PreToolUse"]) == 1


def installed_command(tmp_path):
    cdir = tmp_path / "claude"
    cdir.mkdir()
    assert run_helper(tmp_path, "install").returncode == 0
    data = json.loads((cdir / "settings.json").read_text(encoding="utf-8"))
    return data["hooks"]["PreToolUse"][0]["hooks"][0]["command"]


def run_installed_read(tmp_path, cmd, file_path):
    payload = json.dumps({
        "tool_name": "Read", "tool_input": {"file_path": str(file_path)},
        "hook_event_name": "PreToolUse", "session_id": "t", "cwd": str(tmp_path),
    })
    env = _env(tmp_path)
    env["ACTION_GUARD_ROOTS_FILE"] = str(tmp_path / "roots")
    (tmp_path / "roots").write_text(str(tmp_path))
    return subprocess.run(
        ["bash", "-c", cmd], input=payload, capture_output=True, text=True, timeout=30, env=env,
    )


def test_installed_command_allows_benign_path(tmp_path):
    plain = tmp_path / "plain.txt"
    plain.write_text("hi\n", encoding="utf-8")
    r = run_installed_read(tmp_path, installed_command(tmp_path), plain)
    assert r.returncode == 0 and "deny" not in r.stdout


def test_installed_command_runs_and_respects_off_switch(tmp_path):
    cmd = installed_command(tmp_path)
    protected = tmp_path / "publish.mjs"
    r1 = run_installed_read(tmp_path, cmd, protected)
    assert r1.returncode == 0 and "deny" in r1.stdout

    off = tmp_path / ".config" / "uj-guards" / "disabled" / "action-guard"
    off.parent.mkdir(parents=True, exist_ok=True)
    off.write_text("", encoding="utf-8")

    r2 = run_installed_read(tmp_path, cmd, protected)
    assert r2.returncode == 0 and r2.stdout == ""


@pytest.mark.parametrize("url,host", [
    ("ssh://git@forge.test:2222/a/b", "forge.test:2222"),
    ("git@forge.test:a/b", "forge.test"),
    ("https://forge.test/a/b", "forge.test"),
])
def test_seed_once(tmp_path, url, host):
    subprocess.run(["git", "remote", "set-url", "origin", url], check=True)
    hosts = tmp_path / ".config/uj-guards/action-guard-push-hosts"
    assert run_helper(tmp_path, "check").stdout.strip() == "missing"
    assert not hosts.exists()
    assert run_helper(tmp_path, "install").returncode == 0
    assert hosts.read_text() == host + "\n"
    hosts.write_text("custom\n")
    assert run_helper(tmp_path, "install").returncode == 0
    assert hosts.read_text() == "custom\n"


def test_duplicate_entries(tmp_path):
    command = installed_command(tmp_path)
    settings = tmp_path / "claude/settings.json"
    data = json.loads(settings.read_text())
    data["hooks"]["PreToolUse"] *= 2
    settings.write_text(json.dumps(data))
    assert run_helper(tmp_path, "install").returncode == 0
    group, = json.loads(settings.read_text())["hooks"]["PreToolUse"]
    hook, = group["hooks"]
    assert hook["command"] == command
