"""q116: doctor flags discipline hooks that are not linked into ~/.claude/hooks/discipline or not wired in
settings.json, derived from hooks/discipline/*.sh; --fix runs the installer's own code (install-discipline-hooks.sh).
12-16: handoff-watch-check.sh (#755) was merged but never linked or wired, and `just doctor` said OK."""

import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "hooks/discipline"
INSTALLER = ROOT / "scripts/install-discipline-hooks.sh"
UNWIRED = ROOT / "config/discipline-hooks-unwired.txt"


def unwired() -> set[str]:
    return {line.split("#", 1)[0].split()[0] for line in UNWIRED.read_text().splitlines()
            if line.split("#", 1)[0].strip()}


def expected() -> list[str]:
    return sorted(p.name for p in HOOKS.glob("*.sh") if p.name not in unwired())


def home(tmp_path) -> Path:
    claude = tmp_path / "claude"
    claude.mkdir(exist_ok=True)
    settings = claude / "settings.json"
    if not settings.exists():
        settings.write_text("{}\n")
    return claude


def doctor(tmp_path, *args, hooks_dir: Path | None = None):
    env = {**os.environ, "HOME": str(tmp_path), "CLAUDE_HOME": str(tmp_path / "claude"),
           "UJ_GUARD_INSTALL_ALLOW_WORKTREE": "1"}
    if hooks_dir is not None:
        env["DISCIPLINE_HOOKS_DIR"] = str(hooks_dir)
    return subprocess.run(["bash", str(ROOT / "scripts/refinery-doctor.sh"), "--check", "discipline-hooks", *args],
                          env=env, capture_output=True, text=True, timeout=120, cwd=ROOT)


def test_unlinked_and_unwired_hooks_are_flagged_then_fixed(tmp_path):
    claude = home(tmp_path)
    (claude / ".." / "claude" / "hooks").mkdir(exist_ok=True)
    result = doctor(tmp_path)
    assert result.returncode == 1 and "MIGRATION AVAILABLE" in result.stderr
    assert "handoff-watch-check.sh: not linked" in result.stderr
    assert "handoff-watch-check.sh: not wired" in result.stderr
    assert "chance-check.sh" not in result.stderr          # intentionally unwired, listed with its reason

    fixed = doctor(tmp_path, "--fix")
    assert "FIXED" in fixed.stderr, fixed.stderr[-2000:]
    for name in expected():
        link = claude / "hooks/discipline" / name
        assert link.is_symlink() and link.resolve() == (HOOKS / name).resolve(), name
    wired = (claude / "settings.json").read_text()
    assert all(f"hooks/discipline/{name}" in wired for name in expected())
    again = doctor(tmp_path)
    assert again.returncode == 0 and "OK" in again.stderr, again.stderr[-2000:]


def test_a_new_hook_the_installer_does_not_wire_is_named(tmp_path):
    claude = home(tmp_path)
    doctor(tmp_path, "--fix")
    fake = tmp_path / "fakehooks"
    shutil.copytree(HOOKS, fake, ignore=shutil.ignore_patterns("__pycache__"))
    (fake / "brand-new-guard.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    result = doctor(tmp_path, hooks_dir=fake)
    assert result.returncode == 1
    assert "brand-new-guard.sh: not linked" in result.stderr
    assert "handoff-watch-check.sh" not in result.stderr
    fixed = doctor(tmp_path, "--fix", hooks_dir=fake)
    assert "brand-new-guard.sh" in fixed.stderr and "install-discipline-hooks.sh does not wire it" in fixed.stderr


def test_fix_rewires_one_lost_guard_when_others_are_wired(tmp_path):
    # The first wiring block used to skip edit-surface/grep/push-guard once ANY discipline hook was wired.
    claude = home(tmp_path)
    (claude / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": [
        {"matcher": "*", "hooks": [{"type": "command",
                                    "command": "bash ~/.claude/hooks/discipline/credential-guard.sh || exit 1"}]}]}}))
    result = doctor(tmp_path)
    assert "push-guard.sh: not wired" in result.stderr
    doctor(tmp_path, "--fix")
    wired = (claude / "settings.json").read_text()
    for name in ("edit-surface-guard.sh", "grep-guard.sh", "push-guard.sh"):
        assert wired.count(f"hooks/discipline/{name}") == 1, name
    assert wired.count("credential-guard.sh") == 1


def test_settings_temp_file_sits_beside_settings_json(tmp_path):
    # Codex r1 HIGH: a temp file in /tmp means `mv` across filesystems isn't atomic. With TMPDIR unusable the
    # installer must still wire everything, and leave no temp file behind.
    claude = home(tmp_path)
    env = {**os.environ, "CLAUDE_HOME": str(claude), "HOME": str(tmp_path), "TMPDIR": str(tmp_path / "no-such-dir")}
    r = subprocess.run(["bash", str(INSTALLER)], env=env, capture_output=True, text=True, timeout=120)
    assert "jq transform failed" not in r.stderr, r.stderr[-2000:]
    wired = (claude / "settings.json").read_text()
    assert all(f"hooks/discipline/{name}" in wired for name in expected())
    assert not list(claude.glob(".settings.json.*"))
    assert "mktemp)" not in INSTALLER.read_text()


def test_a_guard_wired_under_the_wrong_event_is_flagged(tmp_path):
    # Codex r1 MEDIUM: a raw-JSON grep passed push-guard wired under PostToolUse.
    claude = home(tmp_path)
    doctor(tmp_path, "--fix")
    data = json.loads((claude / "settings.json").read_text())
    pre = data["hooks"]["PreToolUse"]
    moved = [e for e in pre if any("discipline/push-guard.sh" in h["command"] for h in e["hooks"])]
    data["hooks"]["PreToolUse"] = [e for e in pre if e not in moved]
    data["hooks"].setdefault("PostToolUse", []).extend(moved)
    (claude / "settings.json").write_text(json.dumps(data))
    result = doctor(tmp_path)
    assert result.returncode == 1 and "push-guard.sh: not wired under PreToolUse" in result.stderr


def test_fix_reports_failure_when_the_installer_fails(tmp_path):
    # Codex r1 MEDIUM: --fix said FIXED although the installer exited nonzero.
    # The wiring succeeds; only the fail-closed step fails (a `timeout` shim fails that one call).
    home(tmp_path)
    shim = tmp_path / "bin"
    shim.mkdir()
    real = shutil.which("timeout")
    (shim / "timeout").write_text(f'#!/bin/bash\ncase "$*" in *hooks_fail_closed*) exit 3;; esac\nexec {real} "$@"\n')
    (shim / "timeout").chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "CLAUDE_HOME": str(tmp_path / "claude"),
           "UJ_GUARD_INSTALL_ALLOW_WORKTREE": "1", "PATH": f"{shim}:{os.environ['PATH']}"}
    result = subprocess.run(["bash", str(ROOT / "scripts/refinery-doctor.sh"), "--check", "discipline-hooks", "--fix"],
                            env=env, capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert result.returncode == 1
    assert "FAILED" in result.stderr and "FIXED" not in result.stderr, result.stderr[-1500:]


def test_dangling_link_counts_as_not_linked(tmp_path):
    claude = home(tmp_path)
    doctor(tmp_path, "--fix")
    link = claude / "hooks/discipline/handoff-watch-check.sh"
    link.unlink()
    link.symlink_to(tmp_path / "gone.sh")
    result = doctor(tmp_path)
    assert result.returncode == 1 and "handoff-watch-check.sh: not linked" in result.stderr


def test_every_wired_hook_has_an_installer_block():
    """A hook added to hooks/discipline/ without a wiring block in the installer fails CI, not a live session."""
    text = INSTALLER.read_text()
    missing = [n for n in expected() if f"hooks/discipline/{n}" not in text]
    assert missing == []


def test_unwired_list_names_real_hooks_with_reasons():
    for line in UNWIRED.read_text().splitlines():
        body = line.split("#", 1)
        if not body[0].strip():
            continue
        assert (HOOKS / body[0].split()[0]).is_file(), line
        assert len(body) == 2 and body[1].strip(), f"no reason given: {line}"


def test_install_reliability_sources_the_extracted_section():
    text = (ROOT / "install-reliability.sh").read_text()
    assert 'source "$STACK_ROOT/scripts/install-discipline-hooks.sh"' in text
    assert "hooks/discipline/handoff-watch-check.sh" not in text   # lives only in the extracted file
