"""Exercise the nightly script with real clone refs and stubbed services."""

from datetime import date
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/auto-maintain.sh"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def write_executable(path, script):
    path.write_text(script)
    path.chmod(0o755)


@pytest.fixture
def night(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".code-index/models/all-MiniLM-L6-v2").mkdir(parents=True)
    (home / ".code-index/embed_canary.json").touch()
    project = tmp_path / "project"
    clone = tmp_path / "agent"
    origin = tmp_path / "owner/origin.git"
    origin.parent.mkdir()
    project.mkdir()
    trace = tmp_path / "trace"
    trace.touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Nightly Test")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Nightly Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "nightly@example.test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "nightly@example.test")
    git(project, "init", "-q", "-b", "main")
    git(origin.parent, "init", "-q", "--bare", "-b", "main", str(origin))
    (project / ".gitignore").write_text("state/\n.venv/\n.env\n")
    (project / "CLAUDE.md").write_text("original\n")
    pin = "1" * 40
    pin_source = 'https://example.test/code#' + pin
    (project / "uv.lock").write_text(
        f'[[package]]\nname = "jcodemunch-mcp"\nsource = {{ git = "{pin_source}" }}\n'
    )
    (project / "scripts").mkdir()
    (project / "tests").mkdir()
    (project / "global-skills").mkdir()
    (project / "global-skills/.gitkeep").touch()
    (project / "tests/_bwrap.py").write_text("# test helper\n")
    for name in ("recall_bench.py", "offline_smoke.py", "recall_bench_lib.py"):
        (project / "scripts" / name).write_text(
            'import os\nwith open(os.environ["TRACE"], "a") as trace:\n'
            '    print("recall ran", file=trace)\n'
        )
    git(project, "add", ".")
    git(project, "commit", "-qm", "seed")
    git(project, "remote", "add", "origin", str(origin))
    git(project, "push", "-qu", "origin", "main")
    git(tmp_path, "clone", "-q", str(origin), str(clone))

    upstream = tmp_path / "upstream.git"
    git(tmp_path, "clone", "-q", "--bare", str(origin), str(upstream))
    git(clone, "remote", "set-url", "origin", "https://git.example.test/agent-bot/origin.git")
    git(clone, "remote", "add", "upstream", "https://git.example.test/owner/upstream.git")
    git(clone, "config", "credential.helper", "test-helper")
    write_executable(
        bin_dir / "git",
        """#!/bin/bash
if [[ "$1" == -C && "$2" == "$TEST_CLONE" && ( "$3" == fetch || "$3" == push ) ]]; then
    origin=https://git.example.test/agent-bot/origin.git
    upstream=https://git.example.test/owner/upstream.git
    origin_key=url.$TEST_ORIGIN.insteadOf
    upstream_key=url.$TEST_UPSTREAM.insteadOf
    exec "$REAL_GIT" -c "$origin_key=$origin" -c "$upstream_key=$upstream" "$@"
fi
exec "$REAL_GIT" "$@"
""",
    )

    for repo in (project, clone):
        (repo / "state").mkdir()
        (repo / "state/disabled-features").write_text("recall-bench\n")
    for name in ("jcodemunch-reindex.sh", "jdocmunch-reindex.sh"):
        (project / "scripts" / name).write_text('echo reindex >> "$TRACE"\n')
    (project / "lib").mkdir()
    shutil.copy(ROOT / "lib/eval-verdict.sh", project / "lib")
    (project / "lib/notify.sh").write_text(
        'notify_send_text() { printf "alert %s\n" "$1" >> "$TRACE"; }\n'
    )
    (project / "scripts/uv-lock-pr.py").write_text(
        'import os, sys\n'
        'with open(os.environ["TRACE"], "a") as trace:\n'
        '    print("lock", *sys.argv[1:], file=trace)\n'
        'print("OK stub")\n'
    )
    (project / "scripts/gitea_pr.py").write_text(
        'import json, os, sys\n'
        'with open(os.environ["TRACE"], "a") as trace:\n'
        '    print("pr", json.dumps([os.getcwd(), *sys.argv[1:]]), file=trace)\n'
    )
    write_executable(
        bin_dir / "curl",
        """#!/bin/bash
case "${!#}" in
    *...HEAD) echo '{"ahead_by": 21}' ;;
    *...*) echo '{"commits": [{"commit": {"message": "docs changed"}}]}' ;;
esac
""",
    )
    write_executable(
        bin_dir / "uv",
        """#!/bin/bash
printf 'uv %s %s\n' "$PWD" "$*" >> "$TRACE"
if [[ -v PR_ONLY || -v RUN_ROOT || -v STATE_DIR ]]; then
    echo "exported internal settings" >> "$TRACE"
fi
if [[ "${AUTO_MAINTAIN_PR_ONLY:-0}" == 1 ]]; then
    [[ ! -v UV_PROJECT && ! -v UV_WORKING_DIR && ! -v UV_CONFIG_FILE ]] || exit 99
fi
if [[ "$1" == lock ]]; then
    sed -i 's/1111/2222/g' uv.lock
fi
""",
    )
    write_executable(
        bin_dir / "claude",
        """#!/bin/bash
set -e
printf 'claude %s\n' "$PWD" >> "$TRACE"
[[ "$2" == *"$PWD"* ]]
if [[ "${AUTO_MAINTAIN_PR_ONLY:-0}" == 1 ]]; then
    [[ ! -v GITEA_TOKEN && ! -v TELEGRAM_BOT_TOKEN && ! -v GITHUB_TOKEN ]]
    [[ "$GIT_TERMINAL_PROMPT" == 0 && "$GIT_ASKPASS" == /bin/false ]]
    [[ "$GIT_CONFIG_COUNT" == 1 && "$GIT_CONFIG_KEY_0" == credential.helper ]]
    [[ -v GIT_CONFIG_VALUE_0 && -z "$GIT_CONFIG_VALUE_0" ]]
    [[ ! -v GIT_CONFIG_VALUE_2 ]]
    [[ -z "$(git config --get credential.helper)" ]]
    printf 'claude credentials cleared\n' >> "$TRACE"
fi
case "$CLAUDE_MODE" in
    push-url) git remote set-url --push origin https://other.example.test/owner/origin.git ;;
    fetch-url) git remote set-url origin https://other.example.test/owner/origin.git ;;
    upstream-url) git remote set-url upstream https://other.example.test/owner/upstream.git ;;
    upstream-push) git remote set-url --push upstream https://other.example.test/owner/upstream.git ;;
    rewrite) git config 'url.https://other.example.test/.pushInsteadOf' https://git.example.test/ ;;
    worktree) git config core.worktree "$PWD" ;;
    venv) printf '# modified\n' >> .venv/bin/python ;;
    gitdir) mv .git "$OUTSIDE"; printf 'gitdir: %s\n' "$OUTSIDE" > .git ;;
    draft)
        mkdir -p global-skills/skill state/skill-drafts
        printf 'draft content\n' > global-skills/skill/SKILL.md
        ln "$OUTSIDE" "$DRAFT_DEST"
        ;;
    symlink) ln -s "$OUTSIDE" state/recall-history.jsonl ;;
    log-symlink) rm state/auto-maintain.log; ln -s "$OUTSIDE" state/auto-maintain.log ;;
    code)
        printf '# modified\n' >> "$CHANGED_CODE"
        git add -f -- "$CHANGED_CODE"
        git commit -qm 'change executable code'
        ;;
esac
if [[ "$CLAUDE_MODE" == main* ]]; then
    if [[ "$CLAUDE_MODE" == main ]]; then
        git restore uv.lock
    fi
    git switch main
elif [[ "$CLAUDE_MODE" == create-main ]]; then
    git restore uv.lock
    git switch -c main
fi
printf 'updated\n' >> CLAUDE.md
git add CLAUDE.md
git commit -qm 'update guidance'
echo 'VERDICT: changed'
""",
    )
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "TRACE": str(trace),
        "REAL_GIT": shutil.which("git"),
        "TEST_CLONE": str(clone),
        "TEST_ORIGIN": str(origin),
        "TEST_UPSTREAM": str(upstream),
        "GITEA_TOKEN": "gitea-stub",
        "GITHUB_TOKEN": "github-stub",
        "QF_AUTO_MAINTAIN_ROOT": str(project),
        "CLAUDE_BIN": str(bin_dir / "claude"),
        "CLAUDE_MODE": "happy",
        "PYTHONPATH": "",
        "TELEGRAM_BOT_TOKEN": "stub",
        "TELEGRAM_CHAT_ID": "stub",
    }
    for var in ("AUTO_MAINTAIN_PR_ONLY", "AUTO_MAINTAIN_CLONE_DIR"):
        env.pop(var, None)
    # Put the same interpreter on PATH even if the test runner uses a venv.
    (bin_dir / "python3").symlink_to(sys.executable)
    return project, clone, origin, trace, env


def snapshot(repo):
    return {p.relative_to(repo): p.read_bytes() for p in repo.rglob("*") if p.is_file()}


def run(night, **overrides):
    project, _, _, _, env = night
    return subprocess.run(
        ["bash", str(SCRIPT)], cwd=project, env={**env, **overrides},
        capture_output=True, text=True, timeout=30,
    )


@pytest.mark.parametrize("target", ["missing", "empty", "relative", "outside", "same", "inside", "alias"])
def test_refuses_invalid_clone(night, tmp_path, target):
    project, _, _, trace, env = night
    inside = project / "inside"
    inside.mkdir()
    git(inside, "init", "-q")
    outside = tmp_path / "outside"
    outside.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(project, target_is_directory=True)
    directories = {
        "empty": "",
        "relative": "inside",
        "outside": str(outside),
        "same": str(project),
        "inside": str(inside),
        "alias": str(alias),
    }
    if target != "outside":
        # Path checks must precede even the first git invocation.
        git_stub = Path(env["CLAUDE_BIN"]).with_name("git")
        write_executable(git_stub, '#!/bin/bash\necho unexpected-git >> "$TRACE"\nexit 99\n')
    options = {"AUTO_MAINTAIN_PR_ONLY": "1"}
    if target != "missing":
        options["AUTO_MAINTAIN_CLONE_DIR"] = directories[target]
    before = snapshot(project)

    result = run(night, **options)

    assert result.returncode != 0
    assert "auto-maintain PR-only" in result.stderr
    assert trace.read_text().startswith("alert ")
    assert "unexpected-git" not in trace.read_text()
    assert snapshot(project) == before


def run_clone(night, **overrides):
    return run(
        night, AUTO_MAINTAIN_PR_ONLY="1", AUTO_MAINTAIN_CLONE_DIR=str(night[1]), **overrides,
    )


def test_refuses_dirty_clone(night):
    project, clone, _, trace, _ = night
    git(clone, "config", "status.showUntrackedFiles", "no")
    (clone / "untracked").write_text("agent work\n")
    before = snapshot(project)

    result = run_clone(night)

    assert result.returncode != 0
    assert "clone is dirty" in result.stderr
    assert trace.read_text().startswith("alert ")
    assert (clone / "untracked").read_text() == "agent work\n"
    assert git(clone, "branch", "--show-current") == "main"
    assert snapshot(project) == before


@pytest.mark.parametrize("mode", ["main", "main-dirty"])
def test_main_commit_trips_post_gate(night, mode):
    project, clone, _, trace, _ = night
    before = snapshot(project)

    result = run_clone(night, CLAUDE_MODE=mode)

    assert result.returncode != 0
    assert "post-gate" in result.stderr
    calls = trace.read_text()
    assert "alert auto-maintain PR-only" in calls
    assert "pr " not in calls
    if mode == "main":
        assert git(clone, "branch", "--show-current").startswith("auto/maintain-")
        assert git(clone, "rev-parse", "main") == git(clone, "rev-parse", "origin/main")
        assert not git(clone, "status", "--porcelain")
    else:
        assert "recovery skipped" in result.stderr
        assert git(clone, "branch", "--show-current") == "main"
        assert git(clone, "rev-parse", "main") != git(clone, "rev-parse", "origin/main")
        assert git(clone, "status", "--porcelain") == "M uv.lock"
    assert snapshot(project) == before


def test_pushes_work_branch_and_opens_pr(night):
    project, clone, origin, trace, env = night
    upstream = env["TEST_UPSTREAM"]
    git(project, "commit", "--allow-empty", "-qm", "advance upstream only")
    git(project, "push", upstream, "main")
    before = snapshot(project)

    result = run_clone(night)

    assert result.returncode == 0, result.stderr
    branch = f"auto/maintain-{date.today():%Y%m%d}"
    assert git(clone, "branch", "--show-current") == branch
    assert git(origin, "rev-parse", branch) == git(clone, "rev-parse", "HEAD")
    assert git(clone, "rev-parse", "HEAD^") == git(upstream, "rev-parse", "main")
    assert git(origin, "rev-parse", "main") != git(upstream, "rev-parse", "main")
    assert git(upstream, "branch", "--list") == "* main"
    assert git(origin, "show", f"{branch}:CLAUDE.md") == "original\nupdated"
    assert not git(clone, "status", "--porcelain")
    calls = trace.read_text().splitlines()
    assert f"lock --repo {clone} heal" in calls
    assert f"lock --repo {clone} open --upstream-repo owner/upstream" in calls
    assert f"uv {clone} lock --project {clone} --upgrade-package jcodemunch-mcp" in calls
    assert f"uv {clone} sync --inexact --project {clone}" in calls
    assert "claude credentials cleared" in calls
    assert f"claude {clone}" in calls
    pr = json.loads(next(line[3:] for line in calls if line.startswith("pr ")))
    assert pr[:6] == [str(clone), "open", "--repo", "owner/upstream", "--head", f"agent-bot:{branch}"]
    assert "--title" in pr and "--body" in pr
    assert snapshot(project) == before


def test_default_still_runs_in_project(night):
    project, clone, origin, trace, _ = night
    before = snapshot(clone)

    result = run(night, AUTO_MAINTAIN_CLONE_DIR=str(clone))

    assert result.returncode == 0, result.stderr
    assert git(project, "branch", "--show-current") == "main"
    assert git(project, "log", "-1", "--format=%s") == "update guidance"
    assert git(origin, "branch", "--list") == "* main"
    calls = trace.read_text()
    assert f"uv {project} lock" in calls
    assert f"claude {project}" in calls
    assert "reindex" in calls
    assert "pr " not in calls
    assert snapshot(clone) == before


@pytest.mark.parametrize("value", ["", "yes", "2"])
def test_rejects_invalid_mode(night, value):
    result = run(night, AUTO_MAINTAIN_PR_ONLY=value)

    assert result.returncode != 0
    assert "must be exactly 0 or 1" in result.stderr
    assert night[3].read_text().startswith("alert ")


@pytest.mark.parametrize("source", ["caller", "env-file"])
def test_legacy_ignores_internal_settings(night, tmp_path, source):
    project, clone, _, trace, _ = night
    outside = tmp_path / "outside"
    settings = dict(PR_ONLY="1", RUN_ROOT=str(outside), STATE_DIR=str(outside))
    if source == "env-file":
        (project / ".env").write_text(
            "unset LOG LOCKFILE UV_LOCK_ACQUIRED\n"
            + "".join(f"{key}={value}\n" for key, value in settings.items())
        )
        settings = {}

    result = run(night, **settings)

    assert result.returncode == 0, result.stderr
    calls = trace.read_text()
    assert f"uv {project} lock" in calls
    assert "reindex" in calls
    assert "exported internal settings" not in calls
    assert not outside.exists()
    assert git(clone, "branch", "--show-current") == "main"


def test_env_is_data_and_git_and_uv_overrides_are_cleared(night, tmp_path):
    project, clone, _, trace, _ = night
    marker = tmp_path / "dotenv-ran"
    (clone / ".env").write_text(
        f'GITHUB_TOKEN="$(touch {marker})"\n'
        f'touch {marker}\n'
        'PR_ONLY=0\n'
        f'RUN_ROOT={project}\n'
        f'STATE_DIR={project / "state"}\n'
        f'GIT_DIR={project / ".git"}\n'
        f'UV_PROJECT={project}\n'
        'TELEGRAM_CHAT_ID="allowed-id"\n'
    )
    (project / "lib/notify.sh").write_text(
        'notify_send_text() { printf "chat %s\\n" "$TELEGRAM_CHAT_ID" >> "$TRACE"; }\n'
    )

    result = run_clone(
        night, GIT_DIR=str(project / ".git"), UV_PROJECT=str(project),
        UV_WORKING_DIR=str(project), UV_CONFIG_FILE=str(project / "uv.toml"),
        GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.worktree",
        GIT_CONFIG_VALUE_0=str(project), GIT_CONFIG_VALUE_2="unused",
    )

    assert result.returncode == 0, result.stderr
    assert not marker.exists()
    assert "chat allowed-id" in trace.read_text()
    assert "claude credentials cleared" in trace.read_text()


def test_refuses_symlinked_env(night, tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("TELEGRAM_CHAT_ID=outside\n")
    (night[1] / ".env").symlink_to(outside)

    result = run_clone(night)

    assert result.returncode != 0
    assert ".env must not be a symlink" in result.stderr
    assert night[3].read_text().startswith("alert ")


@pytest.mark.parametrize("url", ["local", "file:///tmp/repo", "ssh://localhost/tmp/repo"])
@pytest.mark.parametrize("push", [False, True])
def test_refuses_non_http_origin(night, url, push):
    _, clone, origin, trace, _ = night
    flags = ["--push"] if push else []
    git(clone, "remote", "set-url", *flags, "origin", str(origin) if url == "local" else url)

    result = run_clone(night)

    assert result.returncode != 0
    assert "must use HTTP(S)" in result.stderr
    assert trace.read_text().startswith("alert ")


@pytest.mark.parametrize(
    ("mode", "diagnostic"),
    [
        ("fetch-url", "origin URL changed"),
        ("upstream-url", "upstream URL changed"),
        ("upstream-push", "upstream URL changed"),
        ("push-url", "origin URL changed"),
        ("rewrite", "URL rewrite config"),
        ("worktree", "core.worktree"),
        ("symlink", "state destination escapes"),
        ("log-symlink", "state destination escapes"),
    ],
)
def test_post_gate_blocks_publication(night, tmp_path, mode, diagnostic):
    outside = tmp_path / "outside"
    outside.write_text("untouched")

    result = run_clone(night, CLAUDE_MODE=mode, OUTSIDE=str(outside))

    assert result.returncode != 0
    assert diagnostic in result.stderr
    calls = night[3].read_text().splitlines()
    assert any(line.startswith("alert ") for line in calls)
    assert not any(line.startswith("pr ") or " open --upstream-repo " in line for line in calls)
    assert outside.read_text() == "untouched"


@pytest.mark.parametrize("path", [".git/hooks/escape", "state/escape", ".venv/escape", "scripts/escape", "uv.lock"])
def test_refuses_escaping_symlink_before_work(night, tmp_path, path):
    outside = tmp_path / "outside"
    outside.write_text("untouched")
    link = night[1] / path
    link.parent.mkdir(exist_ok=True)
    if link.exists():
        link.unlink()
    link.symlink_to(outside)

    result = run_clone(night)

    assert result.returncode != 0
    assert "clone symlink escapes" in result.stderr
    assert night[3].read_text().startswith("alert ")
    assert outside.read_text() == "untouched"


def test_refuses_project_inside_clone(night):
    project = night[1] / "nested"
    project.mkdir()

    result = run_clone(night, QF_AUTO_MAINTAIN_ROOT=str(project))

    assert result.returncode != 0
    assert "PROJ_ROOT must be outside the clone" in result.stderr


def test_refuses_reverse_worktree(night, tmp_path):
    project = tmp_path / "reverse"
    git(night[1], "worktree", "add", "--detach", str(project))

    result = run_clone(night, QF_AUTO_MAINTAIN_ROOT=str(project))

    assert result.returncode != 0
    assert "shares git metadata" in result.stderr


@pytest.mark.parametrize("has_main", [False, True])
def test_post_gate_restores_original_main(night, has_main):
    clone = night[1]
    if has_main:
        git(clone, "commit", "--allow-empty", "-qm", "local main only")
        local_main = git(clone, "rev-parse", "main")
    else:
        git(clone, "switch", "--detach")
        git(clone, "branch", "-D", "main")

    result = run_clone(night, CLAUDE_MODE="main" if has_main else "create-main")

    assert result.returncode != 0
    assert "post-gate recovery completed" in result.stderr
    if has_main:
        assert git(clone, "rev-parse", "main") == local_main
    else:
        assert git(clone, "branch", "--list", "main") == ""


def test_refuses_to_reset_existing_work_branch(night):
    clone = night[1]
    branch = f"auto/maintain-{date.today():%Y%m%d}"
    git(clone, "switch", "-c", branch)
    git(clone, "commit", "--allow-empty", "-qm", "unpushed work")
    tip = git(clone, "rev-parse", "HEAD")
    git(clone, "switch", "main")

    result = run_clone(night)

    assert result.returncode != 0
    assert "work branch has commits outside START_SHA" in result.stderr
    assert git(clone, "rev-parse", branch) == tip


@pytest.mark.parametrize("path", ["scripts/offline_smoke.py", "scripts/recall_bench_lib.py", "tests/_bwrap.py"])
def test_agent_code_changes_skip_checks(night, path):
    clone = night[1]
    (clone / "state/disabled-features").write_text("")
    python = clone / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    write_executable(python, '#!/bin/bash\necho cap-ran >> "$TRACE"\n')

    result = run_clone(night, CLAUDE_MODE="code", CHANGED_CODE=path)

    assert result.returncode == 0, result.stderr
    calls = night[3].read_text()
    assert "CLAUDE.md cap check skipped because clone code differs" in calls
    assert "cap-ran" not in calls
    if path.startswith("scripts/"):
        assert "Recall bench skipped because clone code differs" in calls
        assert "recall ran" not in calls
    else:
        assert "recall ran" in calls


@pytest.mark.parametrize("mode", ["0", "1"])
def test_held_lock_skips_all_uv_mutations(night, mode):
    project, clone, _, trace, env = night
    root = clone if mode == "1" else project
    # Use a real kernel lock with the wait made nonblocking in the child.
    write_executable(
        Path(env["CLAUDE_BIN"]).with_name("flock"),
        f'#!/bin/bash\nexec "{shutil.which("flock")}" -n "${{@:3}}"\n',
    )
    (root / "state/disabled-features").unlink()
    skill = root / "global-skills/example/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# Example skill\n")
    with (root / "state/uv-lock.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with (root / "uv.lock").open("ab") as lockfile:
            lockfile.write(b"\n# another process is upgrading\n")
        pin = (root / "uv.lock").read_bytes()
        result = run(night, AUTO_MAINTAIN_PR_ONLY=mode, AUTO_MAINTAIN_CLONE_DIR=str(clone))

    assert result.returncode == 0, result.stderr
    calls = trace.read_text().splitlines()
    assert sum("skipping uv maintenance" in line for line in calls) == 1
    # No upgrade ran, so the post-upgrade recall bench doesn't either (same as main); the other parts still run.
    assert "recall ran" not in calls
    assert "alert auto-maintain: drafted 1 skill(s) for approval. " in calls
    draft, = (root / "state/skill-drafts").glob("*-skill-draft.md")
    assert draft.read_text() == skill.read_text()
    assert "auto-maintain complete" in (root / "state/auto-maintain.log").read_text()
    assert ("reindex" in calls) == (mode == "0")
    assert git(root, "branch", "--show-current") == "main"
    assert not any(line.startswith(("uv ", "lock ", "claude ")) for line in calls)
    assert (root / "uv.lock").read_bytes() == pin


def test_post_gate_rechecks_git_directory(night, tmp_path):
    result = run_clone(night, CLAUDE_MODE="gitdir", OUTSIDE=str(tmp_path / "metadata"))

    assert result.returncode != 0
    assert "standalone clone" in result.stderr
    assert not any(" open --upstream-repo " in line for line in night[3].read_text().splitlines())


def test_skill_copy_replaces_hardlinked_destination(night, tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("untouched")
    skill_id = hashlib.md5(b"skill").hexdigest()[:6]
    draft = night[1] / "state/skill-drafts" / f"{skill_id}-skill-draft.md"

    result = run_clone(night, CLAUDE_MODE="draft", OUTSIDE=str(outside), DRAFT_DEST=str(draft))

    assert result.returncode == 0, result.stderr
    assert draft.read_text() == "draft content\n"
    assert outside.read_text() == "untouched"


@pytest.mark.parametrize("remote", ["missing", "local", "same-owner", "base-push"])
def test_refuses_invalid_fork_configuration(night, remote):
    _, clone, origin, trace, _ = night
    if remote == "missing":
        git(clone, "remote", "remove", "upstream")
    elif remote == "local":
        git(clone, "remote", "set-url", "upstream", str(origin))
    elif remote == "same-owner":
        git(clone, "remote", "set-url", "upstream", "https://git.example.test/agent-bot/base.git")
    else:
        git(clone, "remote", "set-url", "--push", "origin", "https://git.example.test/owner/upstream.git")

    result = run_clone(night)

    assert result.returncode != 0
    assert trace.read_text().startswith("alert ")
    assert "uv " not in trace.read_text()


SYSTEM_PYTHON = Path(os.path.realpath("/usr/bin/python3"))


def uv_style_venv(clone):
    """What real `uv venv --python /usr/bin/python3` leaves: bin/python -> the system interpreter (absolute), and
    python3 / python3.N -> python (relative). f6 run 2 builds agent's clone venv exactly this way."""
    bin_dir = clone / ".venv/bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "python").symlink_to(SYSTEM_PYTHON)
    (bin_dir / "python3").symlink_to("python")
    (bin_dir / SYSTEM_PYTHON.name).symlink_to("python")
    return bin_dir


@pytest.mark.skipif(not SYSTEM_PYTHON.name.startswith("python3") or SYSTEM_PYTHON.stat().st_uid != 0,
                    reason="needs a root-owned /usr/bin/python3.N")
def test_uv_venv_interpreter_links_are_allowed(night):
    """q110 follow-up: the clone checks must accept the interpreter links of a real uv venv, or agent's 03:00 run
    stops at startup with 'clone symlink escapes RUN_ROOT'."""
    uv_style_venv(night[1])

    result = run_clone(night)

    assert "clone symlink escapes" not in result.stderr
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(not SYSTEM_PYTHON.name.startswith("python3") or SYSTEM_PYTHON.stat().st_uid != 0,
                    reason="needs a root-owned /usr/bin/python3.N")
def test_uv_venv_interpreter_links_keep_runtime_digest(night):
    """The runtime digest must also accept them, or every post-upgrade check is skipped as 'clone code differs'."""
    clone = night[1]
    (clone / "state/disabled-features").write_text("")
    uv_style_venv(clone)

    result = run_clone(night)

    assert result.returncode == 0, result.stderr
    calls = night[3].read_text()
    assert "skipped because clone code differs" not in calls, calls
    assert "recall ran" in calls, calls


@pytest.mark.parametrize("name, target", [
    ("python", "fake-python3.99"),               # not root-owned, outside RUN_ROOT
    ("pip", SYSTEM_PYTHON),                      # the real interpreter, but not an interpreter link name
    ("python3", Path("/usr/bin/env")),           # root-owned under /usr/bin, but not python3.N
])
def test_other_venv_links_outside_root_still_refused(night, tmp_path, name, target):
    bin_dir = night[1] / ".venv/bin"
    bin_dir.mkdir(parents=True)
    if target == "fake-python3.99":
        target = tmp_path / "python3.99"
        write_executable(target, "#!/bin/sh\nexit 0\n")
    (bin_dir / name).symlink_to(target)

    result = run_clone(night)

    assert result.returncode != 0
    assert "clone symlink escapes" in result.stderr


def test_agent_runtime_changes_skip_checks(night):
    clone = night[1]
    (clone / "state/disabled-features").write_text("")
    python = clone / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    write_executable(python, '#!/bin/bash\necho cap-ran >> "$TRACE"\n')

    result = run_clone(night, CLAUDE_MODE="venv")

    assert result.returncode == 0, result.stderr
    calls = night[3].read_text()
    assert "CLAUDE.md cap check skipped" in calls
    assert "Recall bench skipped" in calls
    assert "cap-ran" not in calls
    assert "recall ran" not in calls
