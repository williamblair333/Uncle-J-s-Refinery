"""Tests for features/antigravity/agy_file_guard.py (Antigravity PreToolUse direct-file-tool guard)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ANTI = Path(__file__).resolve().parents[1] / "features" / "antigravity"
GUARD = ANTI / "agy_file_guard.py"
REPO_PERMS = ANTI / "permissions.json"
sys.path.insert(0, str(ANTI))
import agy_file_guard as guard  # noqa: E402


def _payload(tool_name: str, args: dict, cwd: str = "") -> dict:
    return {
        "hookEventName": "PreToolUse",
        "cwd": cwd,
        "toolCall": {"id": "toolu_test", "name": tool_name, "args": args},
    }


def test_loads_exact_dropped_rules_from_repo_permissions():
    rules = guard.load_dropped_rules(REPO_PERMS)
    assert ("write_file", ".git/") in rules
    assert ("read_file", "**/.env") in rules
    assert ("read_file", "**/.env.*") in rules
    assert ("read_file", "**/*.env") in rules
    assert ("read_file", "**/*creds*") in rules
    assert ("read_file", "**/*secret*") in rules
    assert ("read_file", "**/id_rsa*") in rules
    assert ("read_file", "**/id_ed25519*") in rules
    assert not any(p.startswith("/") for _, p in rules)


@pytest.mark.parametrize(
    "path",
    [
        "/tmp/proj/.env",
        "/tmp/proj/.env.local",
        "/tmp/proj/.env.production",
        "/tmp/proj/prod.env",
        "/tmp/proj/deep/nested/.env",
        "/tmp/proj/aws_creds.json",
        "/tmp/proj/my-secret.txt",
        "/tmp/proj/MY_SECRET.YAML",
        "/home/user/.ssh/id_rsa",
        "/home/user/.ssh/id_rsa.pub",
        "/home/user/.ssh/id_ed25519",
        "/home/user/.ssh/id_ed25519.pub",
    ],
)
@pytest.mark.parametrize("tool", ["read_file", "edit_file", "write_file"])
def test_blocks_restricted_globs_on_file_tools(path, tool):
    res = guard.evaluate(_payload(tool, {"Path": path}), REPO_PERMS)
    assert res["decision"] == "deny"
    assert "reason" in res


@pytest.mark.parametrize(
    "path",
    [
        "/tmp/proj/.git/config",
        "/tmp/proj/.git/hooks/pre-commit",
        "/tmp/proj/sub/.git/HEAD",
        ".git/config",
    ],
)
@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
def test_blocks_git_internals_on_write_and_edit(path, tool, tmp_path):
    res = guard.evaluate(_payload(tool, {"Path": path}, cwd=str(tmp_path)), REPO_PERMS)
    assert res["decision"] == "deny"


@pytest.mark.parametrize(
    "path",
    [
        "/tmp/proj/src/app.py",
        "/tmp/proj/README.md",
        "/tmp/proj/.gitignore",
        "/tmp/proj/.github/workflows/ci.yml",
        "/tmp/proj/env_helper.py",
        "/tmp/proj/features/antigravity/agy_file_guard.py",
    ],
)
@pytest.mark.parametrize("tool", ["read_file", "write_file", "edit_file"])
def test_allows_normal_files_and_non_git_dotfiles(path, tool):
    res = guard.evaluate(_payload(tool, {"Path": path}), REPO_PERMS)
    assert res == {"decision": "allow"}


def test_allows_read_of_git_head_matching_permissions_json():
    res = guard.evaluate(_payload("read_file", {"Path": "/tmp/proj/.git/HEAD"}), REPO_PERMS)
    assert res == {"decision": "allow"}


def test_blocks_symlink_and_posix_symlink_dotdot_traversal(tmp_path):
    # Direct symlink to .env
    env_file = tmp_path / ".env"
    env_file.write_text("DUMMY=1\n")
    link = tmp_path / "innocent.txt"
    link.symlink_to(env_file)
    assert guard.evaluate(_payload("read_file", {"Path": str(link)}), REPO_PERMS)["decision"] == "deny"

    # POSIX traversal: symlink_dir/../.env resolves symlink_dir BEFORE applying ".."
    vault = tmp_path / "vault"
    sub = vault / "sub"
    sub.mkdir(parents=True)
    (vault / ".env").write_text("DUMMY=2\n")
    work = tmp_path / "work"
    work.mkdir()
    (work / "jump").symlink_to(sub)
    tricky = str(work / "jump" / ".." / ".env")
    assert guard.evaluate(_payload("read_file", {"Path": tricky}), REPO_PERMS)["decision"] == "deny"

    # Also test symlink_dir/../plain -> where target is .git/config via symlink + dotdot
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "config").write_text("[core]\n")
    (repo / "src").mkdir()
    (work / "src_link").symlink_to(repo / "src")
    git_tricky = str(work / "src_link" / ".." / ".git" / "config")
    assert guard.evaluate(_payload("write_file", {"Path": git_tricky}), REPO_PERMS)["decision"] == "deny"


def test_rejects_relative_path_when_cwd_unknown():
    assert guard.evaluate(_payload("read_file", {"Path": "README.md"}, cwd=""), REPO_PERMS)["decision"] == "deny"
    assert guard.evaluate(_payload("read_file", {"Path": "../.env"}, cwd=""), REPO_PERMS)["decision"] == "deny"


def test_blocks_relative_path_resolved_against_cwd(tmp_path):
    sub = tmp_path / "nested"
    sub.mkdir()
    assert guard.evaluate(_payload("read_file", {"Path": "../.env.local"}, cwd=str(sub)), REPO_PERMS)["decision"] == "deny"
    assert guard.evaluate(_payload("read_file", {"Path": "ok.py"}, cwd=str(sub)), REPO_PERMS) == {"decision": "allow"}


@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
def test_protects_guard_script_and_policy_and_hooks_from_writes(tool):
    for protected in (
        str(GUARD),
        str(REPO_PERMS),
        str(Path.home() / ".gemini" / "config" / "hooks.json"),
        str(Path.home() / ".gemini" / "antigravity-cli" / "settings.json"),
    ):
        res = guard.evaluate(_payload(tool, {"Path": protected}), REPO_PERMS)
        assert res["decision"] == "deny"
    # Reading the guard script or permissions.json remains allowed.
    assert guard.evaluate(_payload("read_file", {"Path": str(REPO_PERMS)}), REPO_PERMS) == {"decision": "allow"}


@pytest.mark.parametrize(
    "cmd",
    [
        "cat .env",
        "head -n 5 /tmp/proj/.env.local",
        "cat /home/user/.ssh/id_rsa",
        "cat /home/user/.ssh/id_ed25519.pub",
        "sed -n 1p prod.env",
        "echo evil >> .git/config",
        "tee .git/hooks/pre-commit",
        f"echo bad > {REPO_PERMS}",
    ],
)
def test_blocks_restricted_and_protected_shell_commands(cmd, tmp_path):
    res = guard.evaluate(_payload("run_command", {"CommandLine": cmd}, cwd=str(tmp_path)), REPO_PERMS)
    assert res["decision"] == "deny"


def test_blocks_shell_command_referencing_existing_restricted_file_or_symlink(tmp_path):
    creds = tmp_path / "aws_creds.json"
    creds.write_text("{}\n")
    assert guard.evaluate(_payload("run_command", {"CommandLine": "cat aws_creds.json"}, cwd=str(tmp_path)), REPO_PERMS)["decision"] == "deny"

    env_file = tmp_path / ".env"
    env_file.write_text("X=1\n")
    link = tmp_path / "plain.txt"
    link.symlink_to(env_file)
    assert guard.evaluate(_payload("run_command", {"CommandLine": "cat plain.txt"}, cwd=str(tmp_path)), REPO_PERMS)["decision"] == "deny"


@pytest.mark.parametrize(
    "cmd",
    [
        "git status",
        "rg secret src/",
        "pytest tests/test_agy_file_guard.py",
        "cat README.md",
    ],
)
def test_allows_safe_shell_commands(cmd, tmp_path):
    res = guard.evaluate(_payload("run_command", {"CommandLine": cmd}, cwd=str(tmp_path)), REPO_PERMS)
    assert res == {"decision": "allow"}


def test_fail_closed_on_missing_or_empty_permissions_or_bad_payload(tmp_path):
    missing = tmp_path / "nope.json"
    assert guard.evaluate(_payload("read_file", {"Path": "/tmp/a.py"}), missing)["decision"] == "deny"

    empty_perms = tmp_path / "empty.json"
    empty_perms.write_text(json.dumps({"deny": ["command(rm)", "read_file(/opt/proj/review)"]}))
    assert guard.evaluate(_payload("read_file", {"Path": "/tmp/a.py"}), empty_perms)["decision"] == "deny"

    assert guard.evaluate(_payload("read_file", {}), REPO_PERMS)["decision"] == "deny"
    assert guard.evaluate({}, REPO_PERMS)["decision"] == "deny"


def _run_cli(stdin: str) -> dict:
    p = subprocess.run(
        [sys.executable, str(GUARD), "--permissions", str(REPO_PERMS)],
        input=stdin, text=True, capture_output=True, check=True,
    )
    return json.loads(p.stdout)


def test_cli_subprocess_contract():
    out_deny = _run_cli(json.dumps(_payload("read_file", {"Path": "/tmp/app/.env"})))
    assert out_deny["decision"] == "deny"
    assert ".env" in out_deny["reason"]
    assert _run_cli(json.dumps(_payload("read_file", {"Path": "/tmp/app/main.py"}))) == {"decision": "allow"}
    assert _run_cli("{not valid json")["decision"] == "deny"
