"""Exercise push-test selection in a real Git repo and through the Bash hook."""

import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import preflight_gate as pg  # noqa: E402
import preflight_push_tests as preflight  # noqa: E402

SCRIPT = REPO / "scripts" / "preflight_push_tests.py"
CONFIG = REPO / ".claude" / "preflight.toml"


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("PREFLIGHT_PUSH_BASE", raising=False)
    monkeypatch.delenv("PREFLIGHT_PUSH_BUDGET", raising=False)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setattr(pg, "LOG", tmp_path / "nolog" / "hook-blocks.log")

    git(tmp_path, "init", "-q", "-b", "topic")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "widget.py").write_text("VALUE = 1\n")
    (tmp_path / "settings.cfg").write_text("enabled\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_widget.py").write_text(
        "import widget\n\ndef test_value():\n    assert widget.VALUE == 1, 'widget broke'\n"
    )
    (tests / "test_config.py").write_text(
        "from pathlib import Path\n\ndef test_config():\n"
        "    assert Path('settings.cfg').read_text().strip() == 'enabled', 'config broke'\n"
    )
    (tests / "conftest.py").touch()
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").touch()
    (tests / "test_docs.py").write_text(
        "# README.md is mentioned without a directory\ndef test_docs():\n    pass\n"
    )
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "initial")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    return tmp_path


def run_check(repo):
    return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo,
                          capture_output=True, text=True, timeout=30)


def test_unchanged_branch(repo):
    result = run_check(repo)
    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        "preflight push-tests: 0 files changed, 0 test files selected",
        "no tests touch the changed files",
    ]


def test_committed_module_change_runs_referencing_test(repo):
    (repo / "widget.py").write_text("VALUE = 2\n")
    git(repo, "commit", "-qam", "change widget")
    result = run_check(repo)
    assert result.returncode == 1
    assert result.stdout.startswith("preflight push-tests: 1 files changed, 1 test files selected\n")
    assert "Selected test files: tests/test_widget.py" in result.stdout
    assert "AssertionError: widget broke" in result.stdout


def test_config_change_runs_referencing_test(repo):
    (repo / "settings.cfg").write_text("disabled\n")
    git(repo, "add", "settings.cfg")
    result = run_check(repo)
    assert result.returncode == 1
    assert "Selected test files: tests/test_config.py" in result.stdout
    assert "AssertionError: config broke" in result.stdout


def test_changed_test_runs_directly(repo):
    (repo / "tests/test_docs.py").write_text("def test_docs():\n    assert False, 'edited test'\n")
    result = run_check(repo)
    assert result.returncode == 1
    assert "AssertionError: edited test" in result.stdout


def test_generic_basename_does_not_select(repo):
    (repo / "docs/README.md").write_text("edited\n")
    result = run_check(repo)
    assert result.returncode == 0
    assert "1 files changed, 0 test files selected" in result.stdout
    assert "no tests touch the changed files" in result.stdout


@pytest.mark.parametrize("folder", ["changelog.d", "handoff.d"])
def test_doc_fragments_do_not_select_referencing_tests(repo, folder):
    (repo / folder).mkdir()
    fragment = f"{folder}/2026-12-06-entry.md"
    (repo / fragment).write_text("## Entry\n")
    (repo / "tests/test_fragment.py").write_text(f"# Reads {fragment}\n")
    git(repo, "add", fragment, "tests/test_fragment.py")
    git(repo, "commit", "-qm", "add fragment and referencing test")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / fragment).write_text("## Updated entry\n")
    result = run_check(repo)
    assert result.returncode == 0
    assert "1 files changed, 0 test files selected" in result.stdout


@pytest.mark.parametrize("name", ["x.py", "nested/x.md"])
def test_nonfragment_paths_select_referencing_tests(repo, name):
    path = repo / "changelog.d" / name
    path.parent.mkdir(parents=True)
    path.write_text("changed\n")
    (repo / "tests/test_docs.py").write_text(f"# Reads {path.relative_to(repo)}\ndef test_docs(): pass\n")
    git(repo, "commit", "-qam", "add reference")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "add", str(path))
    result = run_check(repo)
    assert result.returncode == 0, result.stdout
    assert "1 files changed, 1 test files selected" in result.stdout


@pytest.mark.parametrize("changed", [
    "docs/RUNBOOKS.md", "README.md", "CLAUDE.md", "AGENTS.md", "bench/doc-claims-baseline.txt",
])
def test_doc_claims_sources_select_its_test(repo, monkeypatch, changed):
    # f30: a RUNBOOKS-only change skipped test_doc_claims and CI went red (#688, 12-12).
    (repo / "tests/test_doc_claims.py").write_text("def test_claims(): pass\n")
    monkeypatch.chdir(repo)
    assert Path("tests/test_doc_claims.py") in preflight.select_tests({Path(changed)})


@pytest.mark.parametrize("changed", ["docs/sub/x.md", "changelog.d/2026-12-12-x.md", "notes.md"])
def test_other_markdown_does_not_select_doc_claims(repo, monkeypatch, changed):
    (repo / "tests/test_doc_claims.py").write_text("def test_claims(): pass\n")
    monkeypatch.chdir(repo)
    assert Path("tests/test_doc_claims.py") not in preflight.select_tests({Path(changed)})


def test_doc_claims_mapping_matches_what_doc_claims_reads():
    # If doc_claims starts reading other docs, this mapping must follow (pre-mortem f30).
    source = (REPO / "scripts/doc_claims.py").read_text()
    for name in ("README.md", "CLAUDE.md", "AGENTS.md"):
        assert f'"{name}"' in source and name in preflight.DOC_CLAIMS_SOURCES
    assert '(root / "docs").glob("*.md")' in source


def test_conftest_change_selects_all(repo):
    (repo / "tests/conftest.py").write_text("# changed fixtures\n")
    result = run_check(repo)
    assert result.returncode == 0
    assert "1 files changed, 3 test files selected" in result.stdout


def test_budget_overrun_denies(repo, monkeypatch):
    (repo / "tests/test_docs.py").write_text(
        "import time\ndef test_docs():\n    time.sleep(30)\n"
    )
    monkeypatch.setenv("PREFLIGHT_PUSH_BUDGET", "2")
    result = run_check(repo)
    assert result.returncode == 1
    assert "selected tests did not finish in 2 s" in result.stdout
    assert "preflight_push_tests.py --full" in result.stdout


def run_full(repo):
    return subprocess.run([sys.executable, str(SCRIPT), "--full"], cwd=repo,
                          capture_output=True, text=True, timeout=60)


def test_full_run_records_a_pass_that_lets_the_push_through(repo, monkeypatch):
    """Over budget is not a dead end: a --full pass on the committed HEAD unblocks the push."""
    (repo / "tests/test_docs.py").write_text("import time\ndef test_docs():\n    time.sleep(3)\n")
    git(repo, "commit", "-qam", "slow test")
    monkeypatch.setenv("PREFLIGHT_PUSH_BUDGET", "1")
    assert run_check(repo).returncode == 1
    full = run_full(repo)
    assert full.returncode == 0 and "recorded for" in full.stdout, full.stdout
    again = run_check(repo)
    assert again.returncode == 0 and "already passed" in again.stdout


def test_full_pass_is_stale_after_a_new_commit_or_an_edit(repo, monkeypatch):
    (repo / "tests/test_docs.py").write_text("import time\ndef test_docs():\n    time.sleep(3)\n")
    git(repo, "commit", "-qam", "slow test")
    assert run_full(repo).returncode == 0
    monkeypatch.setenv("PREFLIGHT_PUSH_BUDGET", "1")
    (repo / "widget.py").write_text("VALUE = 1\n# edited after the pass\n")
    assert "already passed" not in run_check(repo).stdout        # uncommitted edit: stamp ignored
    git(repo, "commit", "-qam", "new commit")
    assert "already passed" not in run_check(repo).stdout        # new HEAD: stamp ignored


def test_full_run_does_not_record_failures_or_dirty_trees(repo):
    (repo / "widget.py").write_text("VALUE = 2\n")
    git(repo, "commit", "-qam", "break widget")
    fail = run_full(repo)
    assert fail.returncode == 1 and "recorded" not in fail.stdout
    # Fixed, but not committed. A different length than "VALUE = 2\n": a same-size rewrite within the same
    # second can reuse the stale .pyc (Python checks only mtime and size).
    (repo / "widget.py").write_text("VALUE = 1  # fixed\n")
    dirty = run_full(repo)
    assert dirty.returncode == 1 and "not recorded" in dirty.stdout


def test_gate_works_in_a_worktree_cut_before_the_gate_existed(repo, capsys):
    """2026-12-05: a branch from before #506 had no scripts/preflight_push_tests.py, so the gate failed closed on
    every push from its worktree. The run command now takes the script (and .venv) from the main repo."""
    old = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    # The main repo gets the gate and a .venv; the old commit has neither.
    (repo / ".claude").mkdir()
    shutil.copyfile(CONFIG, repo / ".claude/preflight.toml")
    (repo / "scripts").mkdir()
    shutil.copyfile(SCRIPT, repo / "scripts" / SCRIPT.name)
    (repo / ".venv").symlink_to(sys.prefix, target_is_directory=True)
    git(repo, "add", ".claude", "scripts")
    git(repo, "commit", "-qm", "add the gate")
    wt = repo.parent / "old-worktree"
    git(repo, "worktree", "add", "-q", "-b", "old-branch", str(wt), old)
    assert not (wt / "scripts").exists() and not (wt / ".venv").exists()
    (wt / "widget.py").write_text("VALUE = 2\n")                 # a failing change in the old worktree
    payload = {"tool_name": "Bash", "tool_input": {"command": "git push origin old-branch"}, "cwd": str(wt)}
    assert pg.main(io.StringIO(json.dumps(payload)), trusted={repo}) == 0
    reason = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "No such file" not in reason                           # the 2026-12-05 failure mode
    assert "AssertionError: widget broke" in reason               # a real verdict on the worktree's change
    (wt / "widget.py").write_text("VALUE = 1  # back\n")
    assert pg.main(io.StringIO(json.dumps(payload)), trusted={repo}) == 0
    assert capsys.readouterr().out == ""                          # passes once the change is fixed


def test_no_base_skips(repo):
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    result = run_check(repo)
    assert result.returncode == 0
    assert "no base, skipped" in result.stdout


@pytest.mark.parametrize("base", ["main", "override"])
def test_alternate_base(repo, monkeypatch, base):
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    git(repo, "branch", base)
    if base == "override":
        monkeypatch.setenv("PREFLIGHT_PUSH_BASE", base)
    (repo / "widget.py").write_text("VALUE = 2\n")
    git(repo, "commit", "-qam", "change widget")
    result = run_check(repo)
    assert result.returncode == 1
    assert "AssertionError: widget broke" in result.stdout


def test_push_hook_denies_then_allows(repo, capsys):
    (repo / ".claude").mkdir()
    shutil.copyfile(CONFIG, repo / ".claude/preflight.toml")
    (repo / "scripts").mkdir()
    shutil.copyfile(SCRIPT, repo / "scripts" / SCRIPT.name)
    # Make the test environment's pytest available even when system python3 lacks it.
    (repo / ".venv").symlink_to(sys.prefix, target_is_directory=True)
    # The hook should force the project's interpreter regardless of PATH.
    payload = {"tool_name": "Bash", "tool_input": {"command": "git push origin x"},
               "cwd": str(repo)}

    (repo / "widget.py").write_text("VALUE = 2\n")
    assert pg.main(io.StringIO(json.dumps(payload)), trusted={repo}) == 0
    decision = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "push-runs-tests" in decision["permissionDecisionReason"]
    assert "AssertionError: widget broke" in decision["permissionDecisionReason"]

    (repo / "widget.py").write_text("VALUE = 1\n# still changed\n")
    assert pg.main(io.StringIO(json.dumps(payload)), trusted={repo}) == 0
    assert capsys.readouterr().out == ""


def test_repo_gate_config():
    (gate,) = pg.load_gates(CONFIG)
    assert gate["id"] == "push-runs-tests"
    assert gate["_timeout"] == 100
    regex = gate["_re"]
    for command in ("git push", "git push -u origin b", "cd x && git push", "git -C /r push",
                    "true; git push", "echo x | git push", "(git push)", 'git -C "/a b" push'):
        assert regex.search(command), command
    for command in ("git pushd", "git status", "git push --help", "git push origin --help",
                    'echo "git push"'):
        assert regex.search(command) is None, command


def merge_fixture(repo, *, reference=""):
    """Main adds a test that fails only with the topic branch's change."""
    git(repo, "branch", "main")
    (repo / "widget.py").write_text("VALUE = 1\nMERGED_VALUE = 2\n")
    git(repo, "commit", "-qam", "change widget on topic")
    git(repo, "switch", "-q", "main")
    (repo / "tests/test_incoming.py").write_text(
        f"{reference}def test_incoming():\n"
        "    from importlib import import_module\n"
        "    module = import_module('wid' + 'get')\n"
        "    assert getattr(module, 'MERGED_VALUE', 1) == 1, 'incoming test failed'\n"
    )
    git(repo, "add", "tests/test_incoming.py")
    git(repo, "commit", "-qm", "add the incoming test")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "switch", "-q", "topic")


def test_merge_selects_tests_from_both_sides(repo):
    merge_fixture(repo)
    (repo / "tests/test_topic.py").write_text("def test_topic():\n    pass\n")
    git(repo, "add", "tests/test_topic.py")
    git(repo, "commit", "-qm", "add the topic test")
    git(repo, "merge", "-q", "--no-edit", "origin/main")

    result = run_check(repo)
    assert result.returncode == 1, result.stdout
    assert "Selected test files: tests/test_incoming.py tests/test_topic.py tests/test_widget.py" in result.stdout
    assert "incoming test failed" in result.stdout


@pytest.fixture
def bash_push_hook(repo, tmp_path_factory):
    stack = tmp_path_factory.mktemp("preflight-hook")
    hook = stack / "hooks/discipline/preflight-gate.sh"
    hook.parent.mkdir(parents=True)
    shutil.copyfile(REPO / "hooks/discipline/preflight-gate.sh", hook)
    (stack / "scripts").mkdir()
    shutil.copyfile(REPO / "scripts/preflight_gate.py", stack / "scripts/preflight_gate.py")
    (stack / "config").mkdir()
    (stack / "config/preflight-trusted.txt").write_text(f"{repo}\n")

    (repo / ".claude").mkdir()
    shutil.copyfile(CONFIG, repo / ".claude/preflight.toml")
    (repo / "scripts").mkdir()
    shutil.copyfile(SCRIPT, repo / "scripts" / SCRIPT.name)
    (repo / ".venv").symlink_to(sys.prefix, target_is_directory=True)
    git(repo, "add", ".claude", "scripts")
    git(repo, "commit", "-qm", "install push gate")

    def call(command, cwd):
        payload = {"tool_name": "Bash", "tool_input": {"command": command},
                   "cwd": str(cwd), "session_id": "x"}
        result = subprocess.run(["bash", str(hook)], input=json.dumps(payload),
                                capture_output=True, text=True, check=True)
        return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout else {}

    return call


@pytest.mark.parametrize("push", [
    "git push", "true && git push", "false || git push", "true; git push",
    "echo x | git push", "true\ngit push", "cd . && git push",
    "env X=y git push", "command git push",
])
def test_bash_hook_detects_chained_and_wrapped_pushes(repo, bash_push_hook, push):
    (repo / "widget.py").write_text("VALUE = 2\n")
    assert bash_push_hook(push, repo).get("permissionDecision") == "deny"


def test_bash_hook_follows_quoted_cd_after_newline(repo, bash_push_hook, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside-repo")
    wt = outside / "topic checkout"
    git(repo, "worktree", "add", "-qb", "clean-topic", str(wt))
    assert bash_push_hook('cd "topic checkout" && git push -q', outside) == {}
    (wt / "widget.py").write_text("VALUE = 2\n")
    decision = bash_push_hook('cd "topic checkout"\ngit push -q', outside)
    assert "widget broke" in decision["permissionDecisionReason"]


def test_bash_hook_checks_checkout_before_refresh_and_push(repo, bash_push_hook, tmp_path_factory):
    merge_fixture(repo, reference="# widget.py\n")
    outside = tmp_path_factory.mktemp("refresh")
    remote = outside / "remote.git"
    git(outside, "init", "-q", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "config", "push.default", "current")
    wt = outside / "topic"
    git(repo, "switch", "-q", "main")
    git(repo, "worktree", "add", "-q", str(wt), "topic")
    (wt / ".venv").symlink_to(sys.prefix, target_is_directory=True)

    assert run_full(wt).returncode == 0
    assert bash_push_hook("git push -q", wt) == {}
    refresh = outside / "refresh.sh"
    refresh.write_text('git -C "$1" merge -q --no-edit origin/main\n')
    command = (
        "bash refresh.sh topic && cd topic && "
        ".venv/bin/python scripts/preflight_push_tests.py --full 2>&1 | tail -1 && "
        "git push -q 2>&1 | grep -v '^remote'"
    )
    decision = bash_push_hook(command, outside)

    # Exercise the real command against a local bare remote if the hook allows it.
    if not decision:
        subprocess.run(["bash", "-c", command], cwd=outside, capture_output=True, text=True)
    assert not subprocess.check_output(
        ["git", "for-each-ref", "refs/heads/topic"], cwd=remote, text=True
    ), "the unchecked merge was pushed despite the failed preflight"
    assert decision.get("permissionDecision") == "deny"
    assert "separate Bash call" in decision["permissionDecisionReason"]

    # A separate push after refresh must ignore the pass for the previous HEAD.
    subprocess.run(["bash", str(refresh), str(wt)], check=True)
    assert run_full(wt).returncode == 1
    checked = bash_push_hook("git push -q", wt)
    assert "incoming test failed" in checked["permissionDecisionReason"]


@pytest.fixture
def clone(repo):
    git(repo, "branch", "b")
    git(repo, "switch", "-qc", "main")
    git(repo, "commit", "--allow-empty", "-qm", "advance main")
    git(repo, "switch", "-qc", "ahead")
    git(repo, "commit", "--allow-empty", "-qm", "unmerged work")
    git(repo, "switch", "-q", "main")
    git(repo, "clone", "-q", ".", "checkout")
    return repo / "checkout"


@pytest.mark.parametrize("command", [
    "git push origin --delete b",
    "git push --quiet origin -d refs/heads/b",
    "git push origin :b",
    "git push -q origin :refs/heads/b",
    "cd {clone} && git push origin --delete b",
    "cd checkout; git push origin -d b",
    "git -C checkout push origin -d b",
])
def test_merged_delete_skips_failing_worktree(clone, monkeypatch, command):
    (clone / "widget.py").write_text("VALUE = 2\n")
    monkeypatch.setenv("PREFLIGHT_COMMAND", command.format(clone=clone))
    result = run_check(clone if command.startswith("git push") else clone.parent)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == (
        "preflight push-tests: delete-only push of merged branches (b), no tests needed"
    )
    assert not (clone / ".git/preflight-push-tests.ok").exists()


@pytest.mark.parametrize("name", ["ahead", "missing", "topic"])
def test_delete_requires_every_branch_merged(clone, monkeypatch, name):
    if name == "topic":
        git(clone.parent, "branch", "-d", "topic")  # stale origin/topic in clone
    if name == "ahead":
        git(clone, "update-ref", "refs/remotes/origin/ahead", "HEAD")  # fetch must refresh it
    monkeypatch.setenv("PREFLIGHT_COMMAND", f"git push origin --delete b {name}")
    result = run_check(clone)
    assert result.returncode == 1
    assert f"refusing to delete {name}: not merged into origin/main" in result.stdout


@pytest.mark.parametrize("command", [
    "git push origin --delete main",
    "git push origin :main",
    "git push origin -d master",
    "git push origin --delete b main",
])
def test_delete_of_a_trunk_is_refused(clone, monkeypatch, command):
    # main is trivially "merged into main": the gate must still never wave its deletion through (#696 review).
    monkeypatch.setenv("PREFLIGHT_COMMAND", command)
    result = run_check(clone)
    assert result.returncode == 1
    assert "protected trunk or the default branch" in result.stdout


def test_delete_of_the_remote_default_branch_is_refused(clone, monkeypatch):
    git(clone.parent, "switch", "-q", "b")  # the remote's HEAD now names b, which is merged into main
    monkeypatch.setenv("PREFLIGHT_COMMAND", "git push origin --delete b")
    result = run_check(clone)
    assert result.returncode == 1
    assert "refusing to delete b: it's a protected trunk or the default branch" in result.stdout


def test_delete_network_calls_get_more_than_five_seconds(clone, monkeypatch):
    # A real fetch from Gitea took 10 s (12-12); the 5 s local timeout refused every delete in the live sweep.
    seen = {}
    real = preflight.subprocess.run

    def spy(argv, *args, **kwargs):
        if argv[:1] == ["git"] and len(argv) > 3 and argv[3] in ("fetch", "ls-remote"):
            seen.setdefault(argv[3], []).append(kwargs.get("timeout"))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(preflight.subprocess, "run", spy)
    monkeypatch.chdir(clone)
    assert preflight.check_deletions(clone, "origin", ["b"]) == 0
    assert seen["fetch"] and all(t >= 30 for t in seen["fetch"])
    assert seen["ls-remote"] and all(t >= 20 for t in seen["ls-remote"])


def test_delete_fetch_failure(clone, monkeypatch):
    git(clone, "remote", "set-url", "origin", str(clone / "missing.git"))
    monkeypatch.setenv("PREFLIGHT_COMMAND", "git push origin -d b")
    result = run_check(clone)
    assert result.returncode == 1
    assert "missing.git" in result.stderr


@pytest.mark.parametrize("command", [
    None, "git push origin main", "git push origin :b main",
    "git push origin --delete b; rm -rf x", "git push origin --delete $(echo b)",
    "git push origin -d b\ngit push origin main", "git push origin -d $b",
    "git push origin -d b*", "git push origin -d 'b'", "git push origin -d 'b",
    "git push origin -d b --force", "git push origin -d", "git push origin :",
])
def test_other_pushes_select_tests(clone, monkeypatch, command):
    if command is None:
        monkeypatch.delenv("PREFLIGHT_COMMAND", raising=False)
    else:
        monkeypatch.setenv("PREFLIGHT_COMMAND", command)
    assert "test files selected" in run_check(clone).stdout


def test_full_ignores_delete_command(clone, monkeypatch):
    monkeypatch.setenv("PREFLIGHT_COMMAND", "git push origin -d b")
    assert "test files selected" in run_full(clone).stdout
