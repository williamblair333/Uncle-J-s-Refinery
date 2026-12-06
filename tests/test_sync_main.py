"""scripts/sync_main.py and health's check_main_sync (q50, 2026-12-06).

The incident: the main checkout sat 2.7 h behind origin/main because a local uv.lock edit, byte-identical to the one
that merged, made every fast-forward abort, silently.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/sync_main.py"
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}


def g(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=ENV, check=True).stdout


@pytest.fixture
def repos(tmp_path):
    """origin (bare), `main` (the checkout under test) and `other` (where new commits land), each on main."""
    origin, main, other = tmp_path / "origin.git", tmp_path / "main", tmp_path / "other"
    g(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    g(tmp_path, "clone", "-q", str(origin), str(main))
    (main / "uv.lock").write_text("lock v1\n")
    (main / "app.py").write_text("x = 1\n")
    g(main, "add", ".")
    g(main, "commit", "-qm", "init")
    g(main, "push", "-q", "origin", "main")
    g(tmp_path, "clone", "-q", str(origin), str(other))
    return main, other


def land(other, path, text, msg="change"):
    (other / path).write_text(text)
    g(other, "add", path)
    g(other, "commit", "-qm", msg)
    g(other, "push", "-q", "origin", "main")


def run(main, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(main), *args], capture_output=True,
                          text=True, env=ENV, timeout=120)


def head(repo):
    return g(repo, "rev-parse", "HEAD").strip()


def test_up_to_date_is_ok(repos):
    main, _ = repos
    r = run(main, "--check")
    assert r.returncode == 0 and "at origin/main" in r.stdout


def test_behind_and_clean_fast_forwards(repos):
    main, other = repos
    land(other, "app.py", "x = 2\n")
    assert run(main, "--check").returncode == 1
    r = run(main)
    assert r.returncode == 0, r.stdout + r.stderr
    assert head(main) == head(other)


def test_the_incident_identical_uv_lock_is_named_then_healed(repos):
    main, other = repos
    land(other, "uv.lock", "lock v2\n", "#546 lock bump")
    land(other, "app.py", "x = 3\n", "#557")
    (main / "uv.lock").write_text("lock v2\n")  # auto-maintain's local edit, byte-identical to what merged
    assert subprocess.run(["git", "pull", "-q", "--ff-only"], cwd=main, capture_output=True,
                          env=ENV).returncode != 0  # the failure that went unseen
    check = run(main, "--check")
    assert check.returncode == 1
    assert "2 commit(s) behind" in check.stdout and "block the fast-forward: uv.lock" in check.stdout
    r = run(main)
    assert r.returncode == 0, r.stdout + r.stderr
    assert head(main) == head(other)
    assert (main / "uv.lock").read_text() == "lock v2\n"
    assert g(main, "status", "--porcelain", "--", "uv.lock") == ""


def test_a_uv_lock_that_differs_is_never_dropped(repos):
    main, other = repos
    land(other, "uv.lock", "lock v2\n")
    (main / "uv.lock").write_text("lock v3 (real local work)\n")
    before = head(main)
    r = run(main)
    assert r.returncode == 1
    assert "STOP" in r.stdout
    assert (main / "uv.lock").read_text() == "lock v3 (real local work)\n"
    assert head(main) == before


def test_other_local_changes_in_the_way_stop_and_are_named(repos):
    main, other = repos
    land(other, "app.py", "x = 9\n")
    (main / "app.py").write_text("x = 'mine'\n")
    before = head(main)
    r = run(main)
    assert r.returncode == 1
    assert "app.py" in r.stdout and "nothing was discarded" in r.stdout
    assert (main / "app.py").read_text() == "x = 'mine'\n"
    assert head(main) == before


def test_local_commits_are_never_touched(repos):
    main, other = repos
    land(other, "app.py", "x = 4\n")
    (main / "notes.txt").write_text("local\n")
    g(main, "add", "notes.txt")
    g(main, "commit", "-qm", "local commit")
    mine = head(main)
    r = run(main)
    assert r.returncode == 1 and "diverged" in r.stdout
    assert head(main) == mine


def test_off_main_is_not_applicable(repos):
    main, _ = repos
    g(main, "checkout", "-qb", "feature")
    r = run(main, "--check")
    assert r.returncode == 0 and "not on main" in r.stdout


def test_health_warns_and_names_the_blocking_file(repos, tmp_path):
    main, other = repos
    land(other, "uv.lock", "lock v2\n")
    (main / "uv.lock").write_text("lock v2\n")
    g(main, "fetch", "-q", "origin")
    # health resolves sync_main.py under REPO_ROOT; point it at this repo's script with the test checkout as --repo
    hc = (REPO / "healthcheck.sh").read_text(encoding="utf-8")
    fn = re.search(r"^check_main_sync\(\) \{\n.*?^}\n", hc, re.S | re.M).group(0)
    fn = fn.replace('"$REPO_ROOT/scripts/sync_main.py"', f'"{SCRIPT}"').replace('--repo "$REPO_ROOT"',
                                                                               f'--repo "{main}"')
    stubs = "".join(f'{h}() {{ echo "{h.upper()}: $*"; }}\n' for h in ("step", "ok", "warn", "hint", "bad"))
    out = subprocess.run(["bash", "-c", stubs + "MODE=quick\n" + fn + "check_main_sync\n"], capture_output=True,
                         text=True, env=ENV, timeout=120).stdout
    assert "WARN: main checkout is 1 commit(s) behind origin/main" in out
    assert "uv.lock" in out and "HINT: run: just sync-main" in out
