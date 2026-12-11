"""invention-guard install helper and refinery-doctor's invention-guard check.

scripts/invention_guard_install.py is shared by install.sh (5b2) and the doctor, so a lost
symlink or settings entry self-heals with `refinery-doctor --fix --check invention-guard`.
Every test runs against a temp CLAUDE_HOME and HOME; the real ~/.claude is never touched.
"""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER = REPO_ROOT / "scripts" / "invention_guard_install.py"
DOCTOR = REPO_ROOT / "scripts" / "refinery-doctor.sh"
HOOK = REPO_ROOT / "hooks" / "guardrails" / "invention-guard.py"


def _env(tmp_path: Path, claude_dir: Path | None = None) -> dict[str, str]:
    cdir = claude_dir or (tmp_path / "claude")
    return {**os.environ, "HOME": str(tmp_path), "CLAUDE_HOME": str(cdir)}


def run_helper(tmp_path: Path, cmd: str, claude_dir: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HELPER), cmd],
        capture_output=True, text=True, timeout=30, cwd=REPO_ROOT,
        env=_env(tmp_path, claude_dir),
    )


def run_doctor(tmp_path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(DOCTOR), "--check", "invention-guard", *args],
        capture_output=True, text=True, timeout=30, cwd=REPO_ROOT,
        env=_env(tmp_path),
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

    link = cdir / "hooks" / "guardrails" / "invention-guard.py"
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
            if "/guardrails/invention-guard.py" in h.get("command", "")]
    assert len(hits) == 1


def test_install_replaces_stale_marker_command(tmp_path):
    cdir = tmp_path / "claude"
    assert run_helper(tmp_path, "install").returncode == 0
    settings = cdir / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8"))
    groups = data["hooks"]["PreToolUse"]
    expected = groups[0]["hooks"][0].copy()
    groups[0]["hooks"][0]["command"] = "echo /x/guardrails/invention-guard.py"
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
    link = cdir / "hooks" / "guardrails" / "invention-guard.py"
    assert hook["command"].endswith(f"python3 {shlex.quote(str(link))}")
    assert run_helper(tmp_path, "check").stdout.strip() == "installed"
    assert (target.stat().st_mode & 0o777) == 0o640


def test_parity_with_old_inline_5b2(tmp_path):
    text = subprocess.run(
        ["git", "show", "1dea435:install.sh"],
        capture_output=True, text=True, check=True, timeout=30, cwd=REPO_ROOT,
    ).stdout
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if "5b2." in line)
    py_start = next(i for i in range(start, len(lines)) if lines[i].endswith("<<'PY'")) + 1
    py_end = next(i for i in range(py_start, len(lines)) if lines[i] == "PY")
    snippet = "\n".join(lines[py_start:py_end]) + "\n"

    old_dir, new_dir = tmp_path / "old_claude", tmp_path / "new_claude"
    for d in (old_dir, new_dir):
        d.mkdir()
        (d / "settings.json").write_text("{}\n", encoding="utf-8")

    subprocess.run([sys.executable, "-", str(old_dir)], input=snippet, text=True, check=True, timeout=30)
    assert run_helper(tmp_path, "install", claude_dir=new_dir).returncode == 0

    def norm(d: Path) -> dict:
        group = json.loads((d / "settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"][0]
        group["hooks"][0]["command"] = group["hooks"][0]["command"].replace(str(d), "<DIR>")
        return group

    assert norm(new_dir) == norm(old_dir)


def test_blocked_regular_file(tmp_path):
    cdir = tmp_path / "claude"
    link = cdir / "hooks" / "guardrails" / "invention-guard.py"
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
    r = run_doctor(tmp_path, "--fix")
    assert r.returncode == 1 and "INFO" in r.stderr and "FIXED" not in r.stderr
    assert settings.read_text(encoding="utf-8") == '{"hooks": null}'
    assert not (cdir / "hooks").exists()


def test_wrong_symlink_repointed(tmp_path):
    cdir = tmp_path / "claude"
    other = tmp_path / "other.py"
    other.write_text("# other\n", encoding="utf-8")
    link = cdir / "hooks" / "guardrails" / "invention-guard.py"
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
    link = cdir / "hooks" / "guardrails" / "invention-guard.py"
    link.unlink()

    assert run_helper(tmp_path, "check").stdout.strip() == "missing"
    r = run_helper(tmp_path, "install")
    assert r.returncode == 0 and r.stdout.strip() == "installed"
    assert link.is_symlink() and link.resolve() == HOOK.resolve()
    data = json.loads((cdir / "settings.json").read_text(encoding="utf-8"))
    assert len(data["hooks"]["PreToolUse"]) == 1


def test_doctor_invention_guard(tmp_path):
    cdir = tmp_path / "claude"
    cdir.mkdir()
    settings = cdir / "settings.json"
    settings.write_text("{}\n", encoding="utf-8")

    r1 = run_doctor(tmp_path)
    assert r1.returncode == 1 and "MIGRATION AVAILABLE" in r1.stderr
    assert settings.read_text(encoding="utf-8") == "{}\n"

    r2 = run_doctor(tmp_path, "--fix")
    assert "FIXED" in r2.stderr

    r3 = run_doctor(tmp_path)
    assert r3.returncode == 0 and "OK" in r3.stderr


def test_doctor_blocked_leaves_file(tmp_path):
    cdir = tmp_path / "claude"
    link = cdir / "hooks" / "guardrails" / "invention-guard.py"
    link.parent.mkdir(parents=True)
    link.write_text("custom\n", encoding="utf-8")
    (cdir / "settings.json").write_text("{}\n", encoding="utf-8")

    r = run_doctor(tmp_path, "--fix")
    assert r.returncode == 1 and "INFO" in r.stderr and "FIXED" not in r.stderr
    assert link.read_text(encoding="utf-8") == "custom\n"
    assert (cdir / "settings.json").read_text(encoding="utf-8") == "{}\n"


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
    env.pop("INVENTION_ROOTS_FILE", None)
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
    roots = (REPO_ROOT / "config" / "invention-roots.txt").read_text(encoding="utf-8")
    root = next(line for line in map(str.strip, roots.splitlines()) if line and not line.startswith("#"))
    protected = Path(root.replace("*", "a")) / "x.png"
    r1 = run_installed_read(tmp_path, cmd, protected)
    assert r1.returncode == 0 and "deny" in r1.stdout

    off = tmp_path / ".config" / "uj-guards" / "disabled" / "invention-guard"
    off.parent.mkdir(parents=True, exist_ok=True)
    off.write_text("", encoding="utf-8")

    r2 = run_installed_read(tmp_path, cmd, protected)
    assert r2.returncode == 0 and r2.stdout == ""
