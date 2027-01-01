"""Commit guard decisions when the documentation check fails."""
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import commit_doc_guard as cdg  # noqa: E402


@pytest.fixture
def broken_guard(monkeypatch, capsys):
    def fail(*args):
        raise subprocess.TimeoutExpired("git -C /private/repo", 10)

    monkeypatch.setattr(cdg, "decide", fail)
    monkeypatch.delenv("COMMIT_DOC_GUARD_FAIL_OPEN", raising=False)

    def run(command):
        payload = json.dumps({"tool_input": {"command": command}})
        monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
        assert cdg.main() == 0
        return capsys.readouterr()

    return run


@pytest.mark.parametrize("command", ["git commit -m x", "git -C repo commit -m x"])
def test_commit_error_denies_without_exception_details(broken_guard, command):
    result = broken_guard(command)
    assert result.err == ""
    assert json.loads(result.out) == {"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": (
            "commit_doc_guard hit an internal error (TimeoutExpired); the commit wasn't "
            "checked, so it's blocked. Retry the commit; if the guard itself is broken, "
            "set COMMIT_DOC_GUARD_FAIL_OPEN=1 for that one command.")}}


def test_non_commit_error_allows_silently(broken_guard):
    result = broken_guard("ls")
    assert result.out == result.err == ""


def test_commit_error_override_warns(broken_guard, monkeypatch):
    monkeypatch.setenv("COMMIT_DOC_GUARD_FAIL_OPEN", "1")
    result = broken_guard("git commit -m x")
    assert result.out == ""
    assert result.err == ("commit_doc_guard: internal error (TimeoutExpired), "
                          "allowed by COMMIT_DOC_GUARD_FAIL_OPEN\n")


def test_normal_commit_missing_docs_still_denied(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".session-end.yml").write_text("mandatory: [CHANGELOG.md]\n")
    (tmp_path / "code.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "code.py"], cwd=tmp_path, check=True)
    monkeypatch.setenv("COMMIT_DOC_GUARD_ROOT", str(tmp_path))
    monkeypatch.setenv("COMMIT_DOC_GUARD_FAIL_OPEN", "1")
    payload = {"tool_input": {"command": "git commit -m x"}, "cwd": str(tmp_path)}
    result = subprocess.run([sys.executable, str(SCRIPTS / "commit_doc_guard.py")],
                            input=json.dumps(payload), text=True, capture_output=True, check=True)
    decision = json.loads(result.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "missing docs: CHANGELOG.md" in decision["permissionDecisionReason"]
    assert result.stderr == ""


@pytest.fixture
def staged_repo(tmp_path, monkeypatch):
    """A repo with a staged .py file and no policy yet; returns (repo, gate), gate() being the deny reason or None."""
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "code.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "code.py"], cwd=repo, check=True)
    monkeypatch.delenv("COMMIT_DOC_GUARD_FAIL_OPEN", raising=False)

    def gate(*python_flags, command="git commit -m x"):
        payload = {"tool_input": {"command": command}, "cwd": str(repo)}
        r = subprocess.run([sys.executable, *python_flags, str(SCRIPTS / "commit_doc_guard.py")],
                           env={**os.environ, "COMMIT_DOC_GUARD_ROOT": str(repo)},
                           input=json.dumps(payload), text=True, capture_output=True, check=True)
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if r.stdout else None
    return repo, gate


NO_PYYAML = "-S"  # python -S leaves site-packages out


@pytest.mark.parametrize("command", ["git commit -m x", "git --no-pager commit -m x"])
def test_missing_pyyaml_blocks_and_says_so(staged_repo, command):
    repo, gate = staged_repo
    (repo / ".session-end.yml").write_text("mandatory: [CHANGELOG.md]\n")
    reason = gate(NO_PYYAML, command=command)
    assert reason and "PyYAML" in reason and "install.sh" in reason and "\n" not in reason


@pytest.mark.parametrize("policy", [b"mandatory: [CHANGELOG.md\n", b"- just\n- a list\n", b"trigger: words\n", b"\xff\xfe\x00"])
def test_broken_policy_file_blocks_and_names_it(staged_repo, policy):
    repo, gate = staged_repo
    (repo / ".session-end.yml").write_bytes(policy)
    reason = gate()
    assert reason and ".session-end.yml" in reason and "\n" not in reason


def test_no_policy_file_allows_even_without_pyyaml(staged_repo):
    _, gate = staged_repo
    assert gate() is None and gate(NO_PYYAML) is None


@pytest.fixture
def wrapper(tmp_path):
    """A committed checkout holding the wrapper, plus a linked worktree of it; run(root) prints which python ran."""
    main, tree, home = tmp_path / "main", tmp_path / "tree", tmp_path / "home"
    (main / "scripts/lib").mkdir(parents=True)
    home.mkdir()
    for name in ("commit-doc-guard.sh", "lib/pick_python.sh"):
        shutil.copy(SCRIPTS / name, main / "scripts" / name)
    git = ["git", "-C", str(main), "-c", "user.name=t", "-c", "user.email=t@t"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"], ["worktree", "add", "-q", str(tree)]):
        subprocess.run([*git, *args], check=True)

    def fake_python(path, name):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n[ \"$1\" = -c ] && exit 1  # no PyYAML\necho {name}\n")
        path.chmod(0o755)

    fake_python(tmp_path / "bin/python3", "system")

    def run(root, cwd=home, payload="git commit"):
        return subprocess.run(["bash", str(root / "scripts/commit-doc-guard.sh")], cwd=cwd, input=payload, text=True,
                              capture_output=True, check=True,
                              env={"HOME": str(home), "PATH": f"{tmp_path}/bin:/usr/bin:/bin"}).stdout.strip()
    return main, tree, home, fake_python, run


def test_worktree_uses_the_main_checkouts_venv(wrapper):
    main, tree, _, fake_python, run = wrapper
    assert run(tree) == "system"
    fake_python(main / ".venv/bin/python", "main-venv")
    assert run(tree) == run(main) == "main-venv"
    fake_python(tree / ".venv/bin/python", "own-venv")
    assert run(tree) == "own-venv"


def test_session_clone_uses_the_registered_stack_venv(wrapper, tmp_path):
    main, tree, _, fake_python, run = wrapper
    stack, asked = tmp_path / "stack", tmp_path / "asked"
    claude = tmp_path / "bin/claude"
    claude.write_text(f"#!/bin/sh\ntouch {asked}\necho '  Command: {stack}/.venv/bin/jcodemunch-mcp'\n")
    claude.chmod(0o755)
    assert run(main) == "system", "a registered venv that isn't there must not be used"
    fake_python(stack / ".venv/bin/python", "stack-venv")
    assert run(main) == run(tree) == "stack-venv"
    asked.unlink()
    assert run(main, payload="ls") == "system" and not asked.exists(), "the slow lookup ran for a non-commit"


def test_a_venv_in_the_current_folder_is_never_used(wrapper, tmp_path):
    main, _, _, fake_python, run = wrapper
    shutil.rmtree(main / ".git")
    fake_python(tmp_path / "elsewhere/.venv/bin/python", "planted")
    assert run(main, cwd=tmp_path / "elsewhere") == "system"


def test_slow_lookup_is_skipped_when_python3_has_pyyaml(wrapper, tmp_path):
    main, _, _, fake_python, run = wrapper
    asked = tmp_path / "asked"
    for name, body in (("claude", f"touch {asked}"), ("python3", '[ "$1" = -c ] || echo system')):
        (tmp_path / "bin" / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / "bin" / name).chmod(0o755)
    assert run(main) == "system" and not asked.exists()


def test_wrapper_without_the_helper_uses_python3(wrapper):
    main, _, _, _, run = wrapper
    (main / "scripts/lib/pick_python.sh").unlink()
    assert run(main) == "system"


def test_a_message_that_mentions_heredocs_is_parsed():
    command = 'git commit -q -m "tell a heredoc from <<\n\nA << that starts none hid\nthe rest."; git log'
    assert [call.subcommand for call in cdg.parse_git_calls(command, "/r")] == ["commit", "log"]


def test_real_heredoc_bodies_are_still_dropped():
    command = "cat <<A <<'B'\ngit push\nA\ngit tag it's\nB\ngit commit -F - <<-EOF\ngit reset\n\tEOF\ngit log"
    assert [call.subcommand for call in cdg.parse_git_calls(command, "/r")] == ["commit", "log"]


NESTED = (  # from the command refused on 2026-12-25 23:34: shlex ends inside a quote
    "room=$(python3 size.py); sed -i \"s/leaves $(printf \"%'d\" $room | cut -c1-9)/; s/^- It/- William's user\" f.txt\n"
)


@pytest.mark.parametrize("tail,calls", [
    ("git add -A && git commit -q -m \"text: it's done\" && git log --oneline -1", ["add", "commit", "log"]),
    ("(cd sub && git commit -qm x)", ["commit"]),
    ("git -C /w commit -qm x", ["commit"]),
    ("git status --short | head -3", ["status"]),
])
def test_quotes_inside_a_substitution_dont_break_it(tail, calls):
    with pytest.raises(ValueError):
        cdg.shlex.split(NESTED + tail)
    found = cdg.parse_git_calls(NESTED + tail, "/r")
    assert [call.subcommand for call in found] == calls


def test_such_a_commit_is_checked_and_not_refused_as_broken(staged_repo):
    repo, gate = staged_repo
    (repo / ".session-end.yml").write_text("mandatory: [CHANGELOG.md]\n")
    reason = gate(command=NESTED + "git commit -qm x")
    assert reason and "internal error" not in reason and "CHANGELOG.md" in reason


TRAP = "echo \"a $(printf \"%'d\" 5) b's\"\n"     # good bash that shlex can't read


@pytest.mark.parametrize("command,want", [
    ('git commit -qm x', "CHANGELOG.md"),
    ('GIT_AUTHOR_NAME="A B" git commit -qm x', "CHANGELOG.md"),
    ('GIT_AUTHOR_NAME="A B" git commit --no-verify -qm x', "--no-verify"),
    ('git -c user.name="A B" commit -qm x', "CHANGELOG.md"),
    ('git -c user.name="A B" commit --no-verify -qm x', "--no-verify"),
    ('git commit --no-verify -qm x', "--no-verify"),
    ('git -C "{repo}" commit -qm x', "CHANGELOG.md"),
    ('cd "{repo}" && git commit -qm x', "CHANGELOG.md"),
    ('git commit -qm "say why -a matters"', "CHANGELOG.md"),
    ('git commit -qm "drop the -n flag"', "CHANGELOG.md"),
    ('git commit -qm "explain -m chk: messages"', "CHANGELOG.md"),
    ('echo "note (git add x)"; git commit -qm x', "CHANGELOG.md"),
    ('grep "a; git commit" f', None),
    ('ls # git commit', None),
    ('echo "$(git commit -qm x)"', "CHANGELOG.md"),
])
def test_quotes_in_a_substitution_change_no_verdict(staged_repo, tmp_path, command, want):
    repo, gate = staged_repo
    (repo / ".session-end.yml").write_text("mandatory: [CHANGELOG.md]\n")
    spaced = tmp_path / "a b"
    spaced.symlink_to(repo)
    command = command.replace("{repo}", str(spaced))
    with pytest.raises(ValueError):
        cdg.shlex.split(TRAP + command)
    reasons = [gate(command=TRAP + command)]
    if "$(" not in command:     # the last case is new: a commit inside "$(...)" is only seen on this path
        reasons.append(gate(command=command))
    for reason in reasons:
        assert (want in reason and "internal error" not in reason) if want else reason is None


def test_what_still_cant_be_read_stays_refused(staged_repo):
    _, gate = staged_repo
    assert "internal error" in gate(command="echo \"it's $(date)\" it's\ngit commit -qm x")
