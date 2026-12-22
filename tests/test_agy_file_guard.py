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


# ── Surface-write guard tests ─────────────────────────────────────────────

def _isolate_guard(tmp_path, monkeypatch, *, keep_tmp_exempt: bool = False):
    monkeypatch.setattr(guard, "INTERACTIVE_TOKEN_PREFIX", str(tmp_path / "premortem-cleared-"))
    monkeypatch.setattr(guard, "HEADLESS_TOKEN_PATH", tmp_path / "agy-surface-clear.json")
    if not keep_tmp_exempt:
        monkeypatch.setattr(guard, "TMP_SCRATCH_ROOT", "")


def _surface_payload(tool_name: str, args: dict, cwd: str = "", conversation_id: str = "") -> dict:
    p = _payload(tool_name, args, cwd=cwd)
    if conversation_id:
        p["conversationId"] = conversation_id
    return p


@pytest.mark.parametrize(
    "rel",
    [
        "app.py",
        "deploy.SH",
        "pyproject.toml",
        "ci.yml",
        "config.yaml",
        "setup.cfg",
        "tox.ini",
        "my.service",
        "my.timer",
        ".mcp.json",
        "settings.local.json",
        "justfile",
        ".justfile",
        "Dockerfile.dev",
        "settings.json",
        "CLAUDE.md",
        "crontab.prod",
        "scripts/helper.txt",
        "hooks/pre-commit.txt",
        "features/mod/notes.txt",
        ".config/uj-guards/state",
        "hooks/tests/test_guard.py",
        "tests/justfile",
    ],
)
@pytest.mark.parametrize("tool", ["write_file", "edit_file"])
def test_surface_write_denied_without_clearance(tmp_path, monkeypatch, rel, tool):
    _isolate_guard(tmp_path, monkeypatch)
    target = str(tmp_path / "repo" / rel)
    res = guard.evaluate(_surface_payload(tool, {"Path": target}, cwd=str(tmp_path / "repo")), REPO_PERMS)
    assert res["decision"] == "deny"
    assert rel in res["reason"] or target in res["reason"]
    assert "/pre-mortem" in res["reason"]


@pytest.mark.parametrize("decision,cmd", [
    ("allow", "cd repo && rg -n foo install.sh"),
    ("allow", "ls; cat justfile"),
    ("allow", "cd x && rg foo install.sh"),
    ("allow", "sed -n 1,5p install.sh"),
    ("allow", "wc -l install.sh"),
    ("allow", "less justfile"),
    ("allow", "diff install.sh justfile"),
    ("allow", "git diff -- install.sh"),
    ("allow", "git log -p justfile"),
    ("deny", "cat < install.sh"),
    ("allow", "LANG=C /usr/bin/grep rm install.sh"),
    ("allow", "sed -n '1,$p' justfile"),
    ("deny", "sed -n 'w install.sh' a"),
    ("deny", "sed -n 1p install.sh -i"),
    ("deny", "git diff --output=install.sh"),
    ("deny", "sudo cat install.sh > /dev/null; sort -o install.sh install.sh"),
    ("deny", "env cat install.sh"),
    ("deny", "xargs cat < install.sh"),
    ("deny", "file -C -m install.sh"),
    ("deny", "cat justfile && sh -c 'sort x'"),
    ("deny", "eval 'sort x'; cat justfile"),
    ("deny", "rg --hostname-bin=x foo justfile"),
    ("deny", "rg --pre-glob=foo install.sh"),
    *[
        ("deny", template.format(name))
        for name in ("install.sh", "justfile")
        for template in (
            "awk -i inplace 1 {}", "sort -o {0} {0}", "uniq x {}",
            "split -l1 x {}", "tar -xf a.tar {}", "unzip -o a.zip {}",
            "vim -c wq {}", "ex -sc wq {}", "emacs --batch {}", "ed {} <<< w",
        )
    ],
    ("allow", "rg -n foo install.sh"),
    ("allow", "rg justfile"),
    ("allow", "rg -n 'a->b' justfile"),
    ("allow", "grep -n x healthcheck.sh 2>/dev/null"),
    ("allow", "cat install.sh"),
    ("allow", "grep cp install.sh"),
    ("allow", "cat install.sh | grep -n rm"),
    ("allow", "sed -n 1,20p install.sh"),
    ("allow", "rg 'x > y' install.sh"),
    ("allow", "head install.sh > /tmp/out.txt"),
    ("allow", "rg '|' justfile 2>&1"),
    ("allow", "cat justfile && echo x>out"),
    ("deny", "cat justfile\ncp a b"),
    ("deny", "cp $(echo a) install.sh"),
    ("deny", "cp $(echo a) justfile"),
    ("deny", "{ echo install.sh; } | xargs rm"),
    ("deny", "echo install.sh | while read f; do rm $f; done"),
    ("deny", r"printf 'install.sh\n' > l; xargs rm < l"),
    ("deny", "for f in install.sh; do rm $f; done"),
    ("deny", "cat bad\x00path"),
    ("deny", "echo x > install.sh"),
    ("deny", "echo x >>justfile"),
    ("deny", "cat a 2>healthcheck.sh"),
    ("deny", "sed -i s/a/b/ install.sh"),
    ("deny", "sed -Ei s/a/b/ install.sh"),
    ("deny", "sed s/a/b/ --in-place install.sh"),
    ("deny", "sed -ni s/a/b/ justfile"),
    ("deny", "sed -i.bak s/a/b/ justfile"),
    ("deny", "sed --in-place=bak s/a/b/ justfile"),
    ("deny", "tee install.sh < a"),
    ("deny", "cat a | tee -a justfile"),
    ("deny", "cp a install.sh"),
    ("deny", "/bin/cp a install.sh"),
    ("deny", r"\cp a install.sh"),
    ("deny", "rg x a; cp a install.sh"),
    ("deny", "rg --pre tee x install.sh"),
    ("deny", "rg --pre=tee x install.sh"),
    ("deny", "rg --pre cp x install.sh"),
    ("deny", "echo `cp a install.sh`"),
    ("deny", "echo `tee install.sh < a`"),
    ("deny", "x=$(cp a install.sh)"),
    ("deny", "echo >(tee install.sh)"),
    ("deny", "true && mv a justfile"),
    ("deny", r"find . -name x -exec rm install.sh \;"),
    ("deny", "echo install.sh | xargs rm"),
    ("deny", "sudo cp a install.sh"),
    ("deny", "install -m 644 a install.sh"),
    ("deny", "dd if=a of=install.sh"),
    ("deny", "echo x >| install.sh"),
    ("deny", "echo x &> install.sh"),
    ("deny", "echo x >&justfile"),
    ("deny", "echo x<>justfile"),
    ("deny", "echo x>justfile"),
    ("deny", "echo justfile '"),
    ("deny", "echo justfile \\"),
    ("deny", "cp '|' justfile"),
    ("allow", "eval eval eval eval eval cat justfile"),
    ("deny", "eval eval eval eval eval eval cat justfile"),
    ("allow", "sh -c 'git diff -- install.sh'"),
    ("allow", "bash -lc 'git log -p install.sh'"),
    ("allow", "python3 scripts/x.py"),
    ("allow", "/usr/bin/python3.11 -B -u scripts/x.py"),
    ("allow", "git grep needle install.sh"),
    ("deny", "git grep -O needle install.sh"),
    ("deny", "git grep --open-files-in-pager needle install.sh"),
    ("deny", "python3 -m install.sh"),
    ("deny", "bash install.sh install.sh"),
    ("deny", "tree -oinstall.sh"),
    ("deny", "tree --output=install.sh"),
    ("allow", "bash install.sh"),
    ("allow", "sh healthcheck.sh --help"),
    ("allow", "file install.sh"),
    ("allow", "tree ."),
    ("allow", "find . -name install.sh -type f"),
    ("allow", "git ls-files install.sh"),
    ("deny", "python3 x.py install.sh"),
    ("deny", "bash -c 'echo > install.sh'"),
    ("deny", "find . -name x -fprint install.sh"),
    ("deny", "tree -o install.sh"),
    ("deny", "file -C -m install.sh"),
    *[
        ("deny", template.format(name))
        for name in ("install.sh", "justfile", "healthcheck.sh")
        for template in (
            "bash -c 'cp a {}'", 'sh -c "echo x > {}"', "eval 'cp a {}'",
            "su -c 'cp a {}'", "bash -lc 'rm {}'", "sudo sh -c 'tee {} < a'",
            "bash -ec \"sh -c 'cp a {}'\"",
            "find . -name {} -delete", "find . -fprint {}", "find . -fprint0 {}",
            "find . -fprintf {} %p", "find . -fls {}",
            "rsync a {}", "patch {} < a", "sponge {}", "unlink {}", "shred {}",
            "perl -pi -e s/a/b/ {}", "ruby -i.bak -pe x {}",
            "curl -o {} url", "curl -o{} url", "curl --output {} url",
            "curl -O https://example.org/{}", "curl --remote-name https://example.org/{}",
            "wget https://example.org/{}",
            *(f"git {verb} {{}}" for verb in (
                "checkout restore apply mv rm reset clean stash pull merge rebase "
                "am cherry-pick revert switch"
            ).split()),
        )
    ],
    ("deny", "python3 -c \"open('install.sh','w')\""),
])
def test_surface_command_intent(tmp_path, monkeypatch, decision, cmd):
    _isolate_guard(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("install.sh", "justfile", "healthcheck.sh"):
        (repo / name).touch()
    payload = _surface_payload("run_command", {"CommandLine": cmd}, cwd=str(repo))
    result = guard.evaluate(payload, REPO_PERMS)
    assert result["decision"] == decision
    if "\x00" in cmd:
        assert result["reason"].startswith("Fail-closed: ")


def test_surface_run_command_write_denied_without_clearance(tmp_path, monkeypatch):
    _isolate_guard(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        "echo x > app.py",
        "echo x>app.py",
        "tee justfile",
        "cp notes.txt hooks/h.txt",
        "install -m 644 notes.txt app.py",
        "dd if=/dev/zero of=app.py count=1",
        "python3 -c \"open('app.py', 'w').write('x')\"",
        "python -c \"open('app.py', 'w')\"",
        "python3 <<'EOF'\nopen('app.py', 'w').write('x')\nEOF",
    ):
        res = guard.evaluate(_surface_payload("run_command", {"CommandLine": cmd}, cwd=str(repo)), REPO_PERMS)
        assert res["decision"] == "deny", cmd

    for token_cmd in (
        "echo x>/run/agy-surface-clear.json",
        "dd of=/run/agy-surface-clear.json",
        "install notes.txt /run/agy-surface-clear.json",
        "python3 -c \"open('/run/agy-surface-clear.json', 'w')\"",
        "bash <<'EOF'\necho x > /run/agy-surface-clear.json\nEOF",
    ):
        res = guard.evaluate(_surface_payload("run_command", {"CommandLine": token_cmd}, cwd=str(repo)), REPO_PERMS)
        assert res["decision"] == "deny", token_cmd


def test_non_surface_and_test_module_writes_unaffected(tmp_path, monkeypatch):
    _isolate_guard(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    for rel in ("README.md", "notes.txt", "tests/test_app.py", "test/app_test.py"):
        for tool in ("write_file", "edit_file"):
            res = guard.evaluate(_surface_payload(tool, {"Path": str(repo / rel)}, cwd=str(repo)), REPO_PERMS)
            assert res == {"decision": "allow"}, (tool, rel)
    # Case-sensitive test-module exemption: uppercase variants are NOT exempt and are caught as .py surfaces
    for rel in ("tests/TEST_guard.PY", "Tests/test_guard.py"):
        res = guard.evaluate(_surface_payload("write_file", {"Path": str(repo / rel)}, cwd=str(repo)), REPO_PERMS)
        assert res["decision"] == "deny", rel
    # Reading surfaces remains allowed without clearance
    assert guard.evaluate(_surface_payload("read_file", {"Path": str(repo / "app.py")}, cwd=str(repo)), REPO_PERMS) == {"decision": "allow"}


def test_surface_symlink_realpath_checked_and_tmp_exemption(tmp_path, monkeypatch):
    _isolate_guard(tmp_path, monkeypatch, keep_tmp_exempt=True)
    # Real /tmp scratch file is exempted
    assert guard.evaluate(_surface_payload("write_file", {"Path": "/tmp/scratch_probe/foo.py"}), REPO_PERMS) == {"decision": "allow"}
    # Backslash in filename does NOT normalize to /tmp/
    assert guard.evaluate(_surface_payload("write_file", {"Path": "/tmp\\evil.py"}), REPO_PERMS)["decision"] == "deny"
    # Symlink from non-surface name to a surface is denied
    repo = tmp_path / "repo"
    repo.mkdir()
    real_surface = repo / "app.py"
    real_surface.write_text("x = 1\n")
    link = repo / "notes.txt"
    link.symlink_to(real_surface)
    monkeypatch.setattr(guard, "TMP_SCRATCH_ROOT", "")
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(link)}, cwd=str(repo)), REPO_PERMS)["decision"] == "deny"


def test_interactive_clearance_valid_expired_symlink_other_conv(tmp_path, monkeypatch):
    import time as _time

    _isolate_guard(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    target = str(repo / "app.py")
    cid = "conv-123"
    token = tmp_path / f"premortem-cleared-{cid}"
    now = int(_time.time())

    # Valid token allows write_file, edit_file, and run_command write
    token.write_text(json.dumps({"ts": now, "status": "PRE-MORTEM-COMPLETE"}))
    assert guard.evaluate(_surface_payload("write_file", {"Path": target}, cwd=str(repo), conversation_id=cid), REPO_PERMS) == {"decision": "allow"}
    assert guard.evaluate(_surface_payload("edit_file", {"Path": target}, cwd=str(repo), conversation_id=cid), REPO_PERMS) == {"decision": "allow"}
    assert guard.evaluate(_surface_payload("run_command", {"CommandLine": "echo x > app.py"}, cwd=str(repo), conversation_id=cid), REPO_PERMS) == {"decision": "allow"}

    # Other conversation denied
    assert guard.evaluate(_surface_payload("write_file", {"Path": target}, cwd=str(repo), conversation_id="other-conv"), REPO_PERMS)["decision"] == "deny"

    # Expired token denied
    token.write_text(json.dumps({"ts": now - 7201, "status": "PRE-MORTEM-COMPLETE"}))
    assert guard.evaluate(_surface_payload("write_file", {"Path": target}, cwd=str(repo), conversation_id=cid), REPO_PERMS)["decision"] == "deny"

    # Future-skewed token denied
    token.write_text(json.dumps({"ts": now + 120, "status": "PRE-MORTEM-COMPLETE"}))
    assert guard.evaluate(_surface_payload("write_file", {"Path": target}, cwd=str(repo), conversation_id=cid), REPO_PERMS)["decision"] == "deny"

    # Symlinked token denied
    real_tok = tmp_path / "real-tok.json"
    real_tok.write_text(json.dumps({"ts": now, "status": "PRE-MORTEM-COMPLETE"}))
    token.unlink()
    token.symlink_to(real_tok)
    assert guard.evaluate(_surface_payload("write_file", {"Path": target}, cwd=str(repo), conversation_id=cid), REPO_PERMS)["decision"] == "deny"


def test_headless_clearance_root_and_cwd_checks(tmp_path, monkeypatch):
    import os as _os
    import time as _time

    _isolate_guard(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    clear_path = tmp_path / "agy-surface-clear.json"
    now = int(_time.time())
    clear_path.write_text(json.dumps({"ts": now, "root": str(repo), "status": "CALLER-CLEARED"}))

    # Allowed when both target and cwd are under root
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(repo / "app.py")}, cwd=str(repo)), REPO_PERMS) == {"decision": "allow"}

    # Denied when status is missing or not CALLER-CLEARED
    clear_path.write_text(json.dumps({"ts": now, "root": str(repo)}))
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(repo / "app.py")}, cwd=str(repo)), REPO_PERMS)["decision"] == "deny"
    clear_path.write_text(json.dumps({"ts": now, "root": str(repo), "status": "OTHER"}))
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(repo / "app.py")}, cwd=str(repo)), REPO_PERMS)["decision"] == "deny"

    # Denied when token exceeds 4096 bytes or is a FIFO
    clear_path.write_text(json.dumps({"ts": now, "root": str(repo), "status": "CALLER-CLEARED", "pad": "x" * 5000}))
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(repo / "app.py")}, cwd=str(repo)), REPO_PERMS)["decision"] == "deny"
    clear_path.unlink()
    _os.mkfifo(clear_path)
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(repo / "app.py")}, cwd=str(repo)), REPO_PERMS)["decision"] == "deny"
    clear_path.unlink()

    clear_path.write_text(json.dumps({"ts": now, "root": str(repo), "status": "CALLER-CLEARED"}))

    # Denied when target is outside root
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(outside / "app.py")}, cwd=str(repo)), REPO_PERMS)["decision"] == "deny"

    # Denied when symlink inside root points outside root
    ext_py = outside / "ext.py"
    ext_py.write_text("x = 1\n")
    escape = repo / "escape.py"
    escape.symlink_to(ext_py)
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(escape)}, cwd=str(repo)), REPO_PERMS)["decision"] == "deny"

    # The root scopes the clearance, not the hook's cwd: agy sends cwd as `omitempty`, and two
    # edits=True jobs were denied on 2026-12-10 with no usable cwd. Absolute targets under the
    # root pass whatever the cwd; a relative path with no cwd still fails closed.
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(repo / "app.py")}, cwd=str(outside)), REPO_PERMS)["decision"] == "allow"
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(repo / "app.py")}, cwd=""), REPO_PERMS)["decision"] == "allow"
    assert guard.evaluate(_surface_payload("write_file", {"Path": "app.py"}, cwd=""), REPO_PERMS)["decision"] == "deny"

    # The deny names the headless check that failed
    out = guard.evaluate(_surface_payload("write_file", {"Path": str(outside / "app.py")}, cwd=str(repo)), REPO_PERMS)
    assert out["decision"] == "deny" and "outside the cleared root" in out["reason"]

    # Denied when headless token is expired or symlinked
    clear_path.write_text(json.dumps({"ts": now - 7201, "root": str(repo), "status": "CALLER-CLEARED"}))
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(repo / "app.py")}, cwd=str(repo)), REPO_PERMS)["decision"] == "deny"

    real_clear = tmp_path / "real-clear.json"
    real_clear.write_text(json.dumps({"ts": now, "root": str(repo), "status": "CALLER-CLEARED"}))
    clear_path.unlink()
    clear_path.symlink_to(real_clear)
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(repo / "app.py")}, cwd=str(repo)), REPO_PERMS)["decision"] == "deny"


def test_agy_scratch_root_stays_a_surface_without_clearance(tmp_path, monkeypatch):
    """~/.cache/agy-scratch is not exempt like /tmp (Codex review of #644, 2026-12-11): it
    persists and sits beside a writable checkout in sandbox-run, so an uncleared job could stage
    a .py there and run it to write repo surfaces the hook never sees."""
    _isolate_guard(tmp_path, monkeypatch)
    home = tmp_path / "home"
    scratch = home / ".cache" / "agy-scratch" / "repo-1234abcd"
    scratch.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    assert guard.evaluate(_surface_payload("write_file", {"Path": str(scratch / "replay.py")}), REPO_PERMS)["decision"] == "deny"
    assert guard.evaluate(_surface_payload("run_command", {"CommandLine": f"echo x > {scratch / 'run.sh'}"}), REPO_PERMS)["decision"] == "deny"


def test_block_message_says_tmp_is_open_and_it_is(monkeypatch):
    """2026-12-22: inline Python that only read a script was blocked, and nothing told agy
    that a check script under /tmp is allowed."""
    inline = "python3 -c '\nprint(open(\"docs/gates/leak_scan.py\").read())\n'"
    out = guard.evaluate(_payload("run_command", {"CommandLine": inline}, cwd="/home/user/repo"), REPO_PERMS)
    assert out["decision"] == "deny"
    assert "under /tmp and run it from there" in out["reason"]
    for tool, args in (("write_file", {"Path": "/tmp/check.py"}),
                       ("run_command", {"CommandLine": "python3 /tmp/check.py"})):
        assert guard.evaluate(_payload(tool, args, cwd="/home/user/repo"), REPO_PERMS)["decision"] == "allow"

    monkeypatch.setattr(guard, "TMP_SCRATCH_ROOT", "")   # allowance off: no hint
    out = guard.evaluate(_payload("run_command", {"CommandLine": inline}, cwd="/home/user/repo"), REPO_PERMS)
    assert "Throwaway" not in out["reason"]


@pytest.mark.parametrize(
    "token_target",
    [
        "/tmp/premortem-cleared-conv-1",
        "/tmp/premortem-cleared-other",
        "/run/agy-surface-clear.json",
    ],
)
def test_writes_to_token_paths_always_denied(tmp_path, monkeypatch, token_target):
    import time as _time

    _isolate_guard(tmp_path, monkeypatch, keep_tmp_exempt=True)
    cid = "conv-1"
    valid_tok = tmp_path / f"premortem-cleared-{cid}"
    valid_tok.write_text(json.dumps({"ts": int(_time.time()), "status": "PRE-MORTEM-COMPLETE"}))
    for tool in ("write_file", "edit_file"):
        res = guard.evaluate(_surface_payload(tool, {"Path": token_target}, cwd=str(tmp_path), conversation_id=cid), REPO_PERMS)
        assert res["decision"] == "deny"
    cmd_res = guard.evaluate(_surface_payload("run_command", {"CommandLine": f"echo x > {token_target}"}, cwd=str(tmp_path), conversation_id=cid), REPO_PERMS)
    assert cmd_res["decision"] == "deny"
