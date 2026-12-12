"""Exercise action-guard registration with isolated user directories."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


def doctor(tmp_path, *args):
    return subprocess.run(
        ["bash", str(ROOT / "scripts/refinery-doctor.sh"), "--check", "action-guard", *args],
        env={
            **os.environ, "HOME": str(tmp_path), "CLAUDE_HOME": str(tmp_path / "claude"),
            "UJ_GUARD_INSTALL_ALLOW_WORKTREE": "1",
        },
        capture_output=True, text=True, timeout=30, cwd=ROOT,
    )


def test_doctor_action_guard(tmp_path):
    base = tmp_path / "claude"
    base.mkdir()
    settings = base / "settings.json"
    link = base / "hooks/guardrails/action-guard.py"
    settings.write_text("{}\n")

    for missing in ("both", "link", "entry"):
        if missing == "link":
            link.unlink()
        elif missing == "entry":
            settings.write_text("{}\n")

        before = settings.read_bytes()
        result = doctor(tmp_path)
        assert result.returncode == 1 and "MIGRATION AVAILABLE" in result.stderr
        assert "--fix --check action-guard" in result.stderr
        assert settings.read_bytes() == before
        assert link.is_symlink() == (missing == "entry")

        assert "FIXED" in doctor(tmp_path, "--fix").stderr
        assert link.is_symlink() and link.resolve() == ROOT / "hooks/guardrails/action-guard.py"
        assert "action-guard.py" in settings.read_text()
        result = doctor(tmp_path)
        assert result.returncode == 0 and "OK" in result.stderr
        assert "action-guard symlinked and in PreToolUse" in result.stderr


@pytest.mark.parametrize("state", ["blocked", "unreadable"])
def test_doctor_leaves_conflicts_untouched(tmp_path, state):
    base = tmp_path / "claude"
    link = base / "hooks/guardrails/action-guard.py"
    link.parent.mkdir(parents=True)
    if state == "blocked":
        link.write_text("custom")
    settings = base / "settings.json"
    original = "{}" if state == "blocked" else "{"
    settings.write_text(original)
    result = doctor(tmp_path, "--fix")
    assert result.returncode == 1 and "INFO" in result.stderr and "FIXED" not in result.stderr
    assert settings.read_text() == original
    assert not link.is_symlink()
    if state == "blocked":
        assert link.read_text() == "custom"


@pytest.mark.parametrize("state", ["installed", "blocked", "unreadable"])
def test_install_section(tmp_path, state):
    script = (ROOT / "install.sh").read_text()
    start = script.index('step "Installing action-guard PreToolUse hook"')
    assert script.index("invention_guard_install.py") < start
    section = script[start:script.index("# --- 5c.", start)]
    stub = """
set -eu
step() { :; }
ok() { echo "OK $*"; }
warn() { echo "WARN $*"; }
python3() {
    [[ "$CLAUDE_HOME" == "$CLAUDE_DIR" && "$1" == "$STACK_ROOT/scripts/action_guard_install.py" &&
       "$2" == install ]] || return 2
    echo "$STATE"
    [[ "$STATE" == installed ]]
}
"""
    result = subprocess.run(
        ["bash", "-c", stub + section],
        env={"HOME": str(tmp_path), "CLAUDE_DIR": str(tmp_path / "claude"),
             "STACK_ROOT": str(ROOT), "STATE": state},
        capture_output=True, text=True, check=True, timeout=10,
    )
    if state == "installed":
        assert "OK action-guard wired into settings.json" in result.stdout
    else:
        assert f"WARN action-guard not installed ({state})" in result.stdout


@pytest.fixture(params=["action", "invention"])
def guard_checkout(tmp_path, request):
    guard = request.param
    main, linked = tmp_path / "main", tmp_path / "linked"
    base = tmp_path / "claude"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "CLAUDE_HOME": str(base)}
    installer = Path(f"scripts/{guard}_guard_install.py")
    hook = Path(f"hooks/guardrails/{guard}-guard.py")

    def run(*args):
        return subprocess.run(args, cwd=main, env=env, text=True, capture_output=True, timeout=30)

    main.mkdir()
    for path in (installer, hook, Path("scripts/refinery-doctor.sh")):
        (main / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / path, main / path)
    run("git", "init").check_returncode()
    run("git", "add", ".").check_returncode()
    run("git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
        "commit", "-m", "Guard fixtures").check_returncode()
    run("git", "worktree", "add", "--detach", linked).check_returncode()
    for command in ("install", "check"):
        result = run("python3", main / installer, command)
        assert (result.returncode, result.stdout) == (0, "installed\n"), result.stderr

    settings, link = base / "settings.json", base / hook
    before = settings.read_bytes()
    assert link.readlink() == main / hook

    def run_linked(*args):
        result = run(*args)
        assert settings.read_bytes() == before
        assert link.readlink() == main / hook
        return result

    return guard, linked, installer, run_linked


def test_linked_worktree_installer(guard_checkout):
    guard, linked, installer, run = guard_checkout
    commands = ["check", "install"]
    if guard == "action":
        commands.append("uninstall")
    for command in commands:
        result = run("python3", linked / installer, command)
        assert result.stdout == "worktree\n"
        assert result.returncode == (0 if command == "check" else 1)
        assert result.stderr == (
            "run this from the main checkout, not a linked worktree: "
            "the global hook must not point into a worktree that can be removed\n"
        )


@pytest.mark.parametrize("flags", [(), ("--fix",)])
def test_linked_worktree_doctor(guard_checkout, flags):
    guard, linked, _, run = guard_checkout
    name = f"{guard}-guard"
    result = run("bash", linked / "scripts/refinery-doctor.sh", *flags, "--check", name)
    output = result.stdout + result.stderr
    assert f"INFO  {name}: run doctor from the main checkout to check or fix this guard" in output
    assert "MIGRATION" not in output
    assert output.count("run this from the main checkout") == 1
    assert result.returncode == 0
