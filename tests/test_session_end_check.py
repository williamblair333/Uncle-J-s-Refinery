"""Tests for scripts/session-end-check.sh."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "session-end-check.sh"

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@test.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@test.com",
}

BASIC_CONFIG = """\
version: 1
trigger:
  file_types: [".sh", ".py"]
mandatory:
  - CHANGELOG.md
  - HANDOFF.md
"""

CONFIG_WITH_EXCLUDE = """\
version: 1
exclude_paths: ["scout/"]
trigger:
  file_types: [".sh", ".py", ".json"]
mandatory:
  - CHANGELOG.md
  - HANDOFF.md
"""

CONFIG_WITHOUT_EXCLUDE = """\
version: 1
trigger:
  file_types: [".sh", ".py", ".json"]
mandatory:
  - CHANGELOG.md
  - HANDOFF.md
"""


def make_repo(tmp_path: Path, config: str | None = None) -> Path:
    """Create a minimal git repo, optionally with a .session-end.yml."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True, env=GIT_ENV)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True, capture_output=True)
    # Initial commit so HEAD exists
    (tmp_path / "init.txt").write_text("init")
    subprocess.run(["git", "add", "init.txt"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True, env=GIT_ENV)
    if config is not None:
        (tmp_path / ".session-end.yml").write_text(config)
        subprocess.run(["git", "add", ".session-end.yml"], cwd=tmp_path, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "add config"], cwd=tmp_path, check=True, capture_output=True, env=GIT_ENV)
    return tmp_path


def stage(repo: Path, name: str, content: str = "content") -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    subprocess.run(["git", "add", name], cwd=repo, check=True, capture_output=True)


def run_hook(repo: Path, mode: str | None = None) -> subprocess.CompletedProcess:
    cmd = ["bash", str(SCRIPT)]
    if mode:
        cmd.append(mode)
    env = {**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(cmd, cwd=repo, capture_output=True, text=True, env=env)


# ── pre-commit mode ───────────────────────────────────────────────────────────

def test_no_config_passes(tmp_path):
    repo = make_repo(tmp_path)
    stage(repo, "script.sh")
    assert run_hook(repo).returncode == 0


def test_no_trigger_files_passes(tmp_path):
    """Pure doc commit — file-type gate lets it through."""
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "README.md", "updated")
    assert run_hook(repo).returncode == 0


def test_triggered_all_mandatory_staged_passes(tmp_path):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "script.sh")
    stage(repo, "CHANGELOG.md", "## entry")
    stage(repo, "HANDOFF.md", "## handoff")
    assert run_hook(repo).returncode == 0


def test_triggered_missing_changelog_blocks(tmp_path):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "script.sh")
    stage(repo, "HANDOFF.md", "## handoff")
    result = run_hook(repo)
    assert result.returncode == 1
    assert "CHANGELOG.md" in result.stdout


def test_triggered_missing_handoff_blocks(tmp_path):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "script.sh")
    stage(repo, "CHANGELOG.md", "## entry")
    result = run_hook(repo)
    assert result.returncode == 1
    assert "HANDOFF.md" in result.stdout


def test_triggered_missing_both_lists_all(tmp_path):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "script.sh")
    result = run_hook(repo)
    assert result.returncode == 1
    assert "CHANGELOG.md" in result.stdout
    assert "HANDOFF.md" in result.stdout


def test_error_message_contains_hint(tmp_path):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "script.sh")
    result = run_hook(repo)
    assert "--no-verify" in result.stdout


def test_triggered_staged_fragments_pass(tmp_path):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "script.sh")
    stage(repo, "changelog.d/2026-12-06-café.md", "## Changelog entry")
    stage(repo, "handoff.d/2026-12-06-entry.md", "## Handoff entry")
    # The staged blob is what will be committed.
    (repo / "changelog.d/2026-12-06-café.md").write_text("")
    assert run_hook(repo).returncode == 0


@pytest.mark.parametrize("change", ["move", "chmod", "copy", "new"])
def test_gate_requires_fragment_blob_to_be_new_to_head(tmp_path, change):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    fragment = "changelog.d/entry.md"
    source = fragment if change == "chmod" else "docs/existing.md"
    entry = "## Existing entry\n"
    stage(repo, source, entry)
    subprocess.run(["git", "commit", "-m", "add existing entry"], cwd=repo, check=True, capture_output=True)
    stage(repo, "script.sh")
    stage(repo, "HANDOFF.md")

    if change == "move":
        (repo / fragment).parent.mkdir()
        subprocess.run(["git", "mv", source, fragment], cwd=repo, check=True, capture_output=True)
    elif change == "chmod":
        subprocess.run(["git", "update-index", "--chmod=+x", fragment], cwd=repo, check=True, capture_output=True)
    else:
        stage(repo, fragment, "## New entry\n" if change == "new" else entry)

    result = run_hook(repo)
    if change == "new":
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode == 1
        assert "• CHANGELOG.md" in result.stdout


@pytest.mark.parametrize("invalid", ["deleted", "empty", "blank", "bom", "nested", "unstaged"])
def test_invalid_fragment_blocks(tmp_path, invalid):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    fragment = "changelog.d/2026-12-06-entry.md"
    if invalid == "deleted":
        stage(repo, fragment)
        subprocess.run(["git", "commit", "-m", "add fragment"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "rm", fragment], cwd=repo, check=True, capture_output=True)
        (repo / fragment).parent.mkdir(exist_ok=True)
        (repo / fragment).write_text("Recreated after staging the deletion")
    elif invalid == "nested":
        stage(repo, f"nested/{fragment}")
    else:
        stage(repo, fragment, {"blank": " \t\n", "bom": "\ufeff"}.get(invalid, ""))
        if invalid == "unstaged":
            (repo / fragment).write_text("Entry exists only in the working tree")
    stage(repo, "script.sh")
    stage(repo, "HANDOFF.md")
    result = run_hook(repo)
    assert result.returncode == 1
    assert "• CHANGELOG.md" in result.stdout
    assert "Add a fragment (changelog.d/<date>-<topic>.md, handoff.d/<date>-<topic>.md) or stage the doc." in result.stdout


@pytest.mark.parametrize("name", ["README.md", "ReadMe-notes.md", "link.md", "invalid.md"])
def test_staged_fragment_must_be_compilable(tmp_path, name):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "script.sh")
    stage(repo, "HANDOFF.md")
    fragment = repo / "changelog.d" / name
    fragment.parent.mkdir()
    if name == "link.md":
        fragment.symlink_to("../HANDOFF.md")
    else:
        fragment.write_bytes(b"\xff" if name == "invalid.md" else b"Instructions")
    subprocess.run(["git", "add", str(fragment)], cwd=repo, check=True, capture_output=True)

    result = run_hook(repo)
    assert result.returncode == 1
    assert "• CHANGELOG.md" in result.stdout


@pytest.mark.parametrize("name", ["a\nb.md", "a\x1fb.md", "a\x7fb.md", "a-->b.md"])
def test_gate_and_compiler_reject_fragment_with_unsafe_name(tmp_path, name):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "script.sh")
    stage(repo, "HANDOFF.md")
    stage(repo, f"changelog.d/{name}", "## Unsafe entry\n")
    doc = repo / "CHANGELOG.md"
    original = "# Changelog\n"
    doc.write_text(original)

    gate = run_hook(repo)
    result = subprocess.run(
        [sys.executable, str(SCRIPT.with_name("compile_fragments.py"))],
        cwd=repo, capture_output=True, text=True,
    )
    assert gate.returncode == 1
    assert "• CHANGELOG.md" in gate.stdout
    assert result.returncode == 0, result.stderr
    assert "Warning:" in result.stderr
    assert repr(f"changelog.d/{name}") in result.stderr
    assert doc.read_text() == original
    assert (repo / "changelog.d" / name).exists()


def test_security_requires_the_doc(tmp_path):
    repo = make_repo(tmp_path, BASIC_CONFIG + "  - SECURITY.md\n")
    for name in ("script.sh", "CHANGELOG.md", "HANDOFF.md", "security.d/x.md"):
        stage(repo, name)
    result = run_hook(repo)
    assert result.returncode == 1
    assert "• SECURITY.md" in result.stdout


def test_gate_and_compiler_agree_on_mixed_fragment_directory(tmp_path):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    stage(repo, "script.sh")
    stage(repo, "HANDOFF.md")
    (repo / "CHANGELOG.md").write_text("# Changelog\n")
    files = {
        "README.md": b"Instructions",
        "ReadMe-notes.md": b"More instructions",
        "blank.md": b" \t\n",
        "invalid.md": b"\xff",
        "nested/entry.md": b"Nested entry",
        "notes.txt": b"Plain text",
    }
    for name, content in files.items():
        path = repo / "changelog.d" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (repo / "changelog.d/link.md").symlink_to("../HANDOFF.md")
    entry = "changelog.d/entry.md"
    stage(repo, entry, "## Valid entry")
    subprocess.run(["git", "add", "changelog.d"], cwd=repo, check=True, capture_output=True)

    assert run_hook(repo).returncode == 0
    result = subprocess.run(
        [sys.executable, str(SCRIPT.with_name("compile_fragments.py"))],
        cwd=repo, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert (repo / "CHANGELOG.md").read_text() == "# Changelog\n\n<!-- fragment: entry.md sha256:517af27175ce -->\n## Valid entry\n"
    assert not (repo / entry).exists()
    assert all((repo / "changelog.d" / name).read_bytes() == content for name, content in files.items())
    assert (repo / "changelog.d/link.md").is_symlink()

    subprocess.run(["git", "add", "-u", "--", entry], cwd=repo, check=True, capture_output=True)
    result = run_hook(repo)
    assert result.returncode == 1
    assert "• CHANGELOG.md" in result.stdout


# ── stop-hook mode ────────────────────────────────────────────────────────────

def test_stop_hook_never_blocks_even_when_missing(tmp_path):
    """Stop hook mode must always exit 0."""
    repo = make_repo(tmp_path, BASIC_CONFIG)
    # Modify a code file without updating mandatory docs
    (repo / "script.sh").write_text("changed")
    subprocess.run(["git", "add", "script.sh"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "oops"], cwd=repo, check=True, capture_output=True, env=GIT_ENV)
    # Now in stop-hook mode: code changed, docs not — should still exit 0
    assert run_hook(repo, "--stop-hook").returncode == 0


def test_stop_hook_passes_when_no_config(tmp_path):
    repo = make_repo(tmp_path)
    assert run_hook(repo, "--stop-hook").returncode == 0


def test_stop_hook_passes_when_not_triggered(tmp_path):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    (repo / "README.md").write_text("updated")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "doc"], cwd=repo, check=True, capture_output=True, env=GIT_ENV)
    assert run_hook(repo, "--stop-hook").returncode == 0


@pytest.mark.parametrize(
    "content, warns",
    [("## Modified fragment", False), (" \t\n", True), ("\ufeff", True), (None, True)],
    ids=["modified", "blank", "bom", "chmod-only"],
)
def test_stop_hook_checks_working_tree_fragment_content(tmp_path, monkeypatch, content, warns):
    repo = make_repo(tmp_path, BASIC_CONFIG)
    fragment = "changelog.d/2026-12-06-entry.md"
    stage(repo, fragment)
    subprocess.run(["git", "commit", "-m", "add fragment"], cwd=repo, check=True, capture_output=True)
    stage(repo, "script.sh")
    stage(repo, "HANDOFF.md")
    if content is None:
        subprocess.run(["git", "config", "core.fileMode", "true"], cwd=repo, check=True)
        (repo / fragment).chmod(0o755)
    else:
        (repo / fragment).write_text(content)

    (repo / "state").mkdir()
    curl = repo / "curl"
    curl.write_text("#!/bin/sh\ncat >/dev/null\n")
    curl.chmod(0o755)
    monkeypatch.setenv("PATH", f"{repo}:{os.environ['PATH']}")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:ABC-DEF")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")

    assert run_hook(repo, "--stop-hook").returncode == 0
    assert (repo / "state/session-end-dedup.txt").exists() == warns


# ── exclude_paths ─────────────────────────────────────────────────────────────

def test_exclude_paths_pre_commit_scout_only_passes(tmp_path):
    """Pre-commit mode passes when only excluded scout files are staged."""
    repo = make_repo(tmp_path, CONFIG_WITH_EXCLUDE)
    stage(repo, "scout/answers.json", "{}")
    assert run_hook(repo).returncode == 0


def test_exclude_paths_stop_hook_scout_only_passes_no_warning(tmp_path):
    """Stop hook mode exits 0 with no warning when only scout files are modified."""
    repo = make_repo(tmp_path, CONFIG_WITH_EXCLUDE)
    (repo / "state").mkdir(parents=True, exist_ok=True)
    (repo / ".env").write_text("TELEGRAM_BOT_TOKEN=123456:ABC-DEF\nTELEGRAM_CHAT_ID=12345\n")
    stage(repo, "scout/answers.json", '{"initial": true}')
    subprocess.run(["git", "commit", "-m", "add scout answers"], cwd=repo, check=True, capture_output=True, env=GIT_ENV)
    (repo / "scout" / "answers.json").write_text('{"modified": true}')
    result = run_hook(repo, "--stop-hook")
    assert result.returncode == 0
    assert not (repo / "state" / "session-end-dedup.txt").exists()


def test_exclude_paths_pre_commit_scout_plus_code_blocks(tmp_path):
    """Pre-commit mode blocks when scout files plus code are staged without mandatory docs."""
    repo = make_repo(tmp_path, CONFIG_WITH_EXCLUDE)
    stage(repo, "scout/answers.json", "{}")
    stage(repo, "script.py", "print('hello')")
    result = run_hook(repo)
    assert result.returncode == 1
    assert "CHANGELOG.md" in result.stdout
    assert "HANDOFF.md" in result.stdout


def test_no_exclude_paths_scout_alone_blocks(tmp_path):
    """Pre-commit mode blocks on scout files if exclude_paths is not configured."""
    repo = make_repo(tmp_path, CONFIG_WITHOUT_EXCLUDE)
    stage(repo, "scout/answers.json", "{}")
    result = run_hook(repo)
    assert result.returncode == 1
    assert "CHANGELOG.md" in result.stdout
    assert "HANDOFF.md" in result.stdout


# ── the check can't run ─────────────────────────────────────────────────────

@pytest.fixture
def bare(tmp_path):
    """A repo needing docs, with a PATH whose python3 has no PyYAML and whose claude leaves a mark when asked."""
    repo = tmp_path / "repo"
    repo.mkdir()
    make_repo(repo, BASIC_CONFIG)
    stage(repo, "script.sh")
    tools, asked = tmp_path / "bin", tmp_path / "asked"
    tools.mkdir()
    for name, body in (("python3", f'exec {sys.executable} -S "$@"'), ("claude", f"touch {asked}")):
        (tools / name).write_text(f"#!/bin/sh\n{body}\n")
        (tools / name).chmod(0o755)

    def run(*args, script=SCRIPT, cwd=repo):
        env = {"HOME": str(tmp_path), "PATH": f"{tools}:/usr/bin:/bin"}
        return subprocess.run(["bash", str(script), *args], cwd=cwd, capture_output=True, text=True, env=env)
    return repo, run, asked


def link_venv(root):
    """A .venv whose python is this one, PyYAML included."""
    (root / ".venv/bin").mkdir(parents=True)
    python = root / ".venv/bin/python"
    python.write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')
    python.chmod(0o755)


def test_missing_pyyaml_blocks_with_one_plain_line(bare):
    _, run, _ = bare
    r = run()
    lines = [line for line in (r.stdout + r.stderr).splitlines() if line.strip()]
    assert r.returncode == 1 and len(lines) == 1, r.stderr
    assert "PyYAML" in lines[0] and "install.sh" in lines[0]


@pytest.mark.parametrize("policy", ["mandatory: [CHANGELOG.md\n", "- just\n- a list\n", "trigger: words\n"])
def test_broken_policy_blocks_with_one_plain_line(bare, policy):
    repo, run, _ = bare
    link_venv(repo)
    (repo / ".session-end.yml").write_text(policy)
    r = run()
    lines = [line for line in (r.stdout + r.stderr).splitlines() if line.strip()]
    assert r.returncode == 1 and len(lines) == 1 and ".session-end.yml" in lines[0], r.stderr


def test_worktree_uses_the_main_checkouts_venv(bare, tmp_path):
    repo, run, asked = bare
    link_venv(repo)
    tree = tmp_path / "tree"
    subprocess.run(["git", "worktree", "add", "-q", str(tree)], cwd=repo, check=True, capture_output=True, env=GIT_ENV)
    stage(tree, "other.sh")
    r = run(cwd=tree)
    assert r.returncode == 1 and "CHANGELOG.md" in r.stdout and "PyYAML" not in r.stdout + r.stderr
    assert not asked.exists()


def test_stop_hook_never_asks_claude_and_never_blocks(bare):
    _, run, asked = bare
    r = run("--stop-hook")
    assert r.returncode in (0, 1), "exit 2 would block the stop"
    assert "PyYAML" in r.stderr and "Traceback" not in r.stderr and not asked.exists()
    run()
    assert asked.exists(), "the commit gate should have looked for the registered stack"


def test_script_copied_without_its_helper_still_works(bare, tmp_path):
    repo, run, _ = bare
    copy = tmp_path / "old" / SCRIPT.name
    copy.parent.mkdir()
    copy.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    link_venv(repo)
    (tmp_path / "bin/python3").write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')
    r = run(script=copy)
    assert r.returncode == 1 and "CHANGELOG.md" in r.stdout
