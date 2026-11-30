"""Exercise the lock PR workflow against real Git and a local Gitea stub."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "uv-lock-pr.py"
TOKEN = "test-private-token"


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    bare = tmp_path / "origin.git"
    root = tmp_path / "root"
    git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    git(tmp_path, "init", "-b", "main", str(root))
    git(root, "config", "user.email", "test@example.org")
    git(root, "config", "user.name", "Nightly Tester")
    git(root, "remote", "add", "origin", str(bare))
    (root / "uv.lock").write_bytes(b"initial\n")
    (root / "other.txt").write_bytes(b"tracked\n")
    git(root, "add", "uv.lock", "other.txt")
    git(root, "commit", "-m", "Initial")
    git(root, "push", "origin", "main")
    return root, bare


@pytest.fixture
def gitea(monkeypatch):
    state = {"gets": [], "posts": [], "prs": [], "status": 200}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, data):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_GET(self):
            state["gets"].append(self.path)
            if self.headers.get("Authorization") != f"token {TOKEN}":
                self.respond(401, {})
            elif state["status"] != 200:
                self.respond(state["status"], {"error": TOKEN})
            else:
                self.respond(200, state["prs"])

        def do_POST(self):
            if self.headers.get("Authorization") != f"token {TOKEN}":
                self.respond(401, {})
                return
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["posts"].append((self.path, payload))
            pr = {"head": {"ref": payload["head"]}, "html_url": state["url"]}
            state["prs"].append(pr)
            self.respond(201, pr)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        host = f"http://127.0.0.1:{server.server_port}"
        state["url"] = f"{host}/owner/repo/pulls/1"
        monkeypatch.setenv("GITEA_API", f"{host}/api/v1/repos/owner/repo")
        monkeypatch.setenv("GITEA_TOKEN", TOKEN)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield state
        finally:
            server.shutdown()
            thread.join()


def run(root, action, *args, status=0):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), action, "--repo", str(root), *args],
        capture_output=True, text=True, timeout=10,
    )
    assert TOKEN not in result.stdout + result.stderr
    assert result.stderr == ""
    assert result.returncode == status, result.stdout
    return result.stdout.strip()


def dirty(root, content=b"upgraded\n"):
    (root / "uv.lock").write_bytes(content)


def advance_main(tmp_path, bare):
    incoming = tmp_path / "incoming"
    git(tmp_path, "clone", str(bare), str(incoming))
    git(incoming, "config", "user.email", "test@example.org")
    git(incoming, "config", "user.name", "Upstream Tester")
    dirty(incoming)
    git(incoming, "commit", "-am", "Merge upgraded lock")
    git(incoming, "push", "origin", "main")


def test_clean_lock_skips_fetch_and_api(repo):
    root, _ = repo
    git(root, "remote", "remove", "origin")
    assert run(root, "open") == "OK uv.lock clean"
    assert run(root, "heal") == "OK uv.lock clean"


def test_open_pushes_only_lock_and_preserves_checkout(repo, gitea):
    root, bare = repo
    dirty(root)
    (root / "other.txt").write_bytes(b"staged local edit\n")
    git(root, "add", "other.txt")
    original_status = git(root, "status", "--porcelain")
    head = git(root, "rev-parse", "HEAD")
    branch_before = git(root, "branch", "--show-current")

    assert run(root, "open") == f"OPENED {gitea['url']}"
    assert gitea["gets"] == ["/api/v1/repos/owner/repo/pulls?state=open&limit=50"]
    [(path, payload)] = gitea["posts"]
    assert path == "/api/v1/repos/owner/repo/pulls"
    assert payload["base"] == "main"
    branch = payload["head"]
    assert branch.startswith("auto/uv-lock-")
    assert git(bare, "rev-list", "--count", f"main..{branch}") == "1"
    assert git(bare, "diff-tree", "--no-commit-id", "--name-only", "-r", branch) == "uv.lock"
    assert git(bare, "show", f"{branch}:uv.lock") == "upgraded"
    assert git(bare, "show", "-s", "--format=%an <%ae>", branch) == (
        "Nightly Tester <test@example.org>"
    )
    assert git(bare, "rev-parse", "main") == head
    assert git(root, "rev-parse", "HEAD") == head
    assert git(root, "branch", "--show-current") == branch_before
    assert git(root, "status", "--porcelain") == original_status
    assert (root / "uv.lock").read_bytes() == b"upgraded\n"
    assert len(git(root, "worktree", "list").splitlines()) == 1


def test_open_updates_existing_pr_by_fast_forward(repo, gitea):
    root, bare = repo
    dirty(root)
    run(root, "open")
    branch = gitea["posts"][0][1]["head"]
    first = git(bare, "rev-parse", branch)

    dirty(root, b"another update\n")
    assert run(root, "open") == f"UPDATED {gitea['url']}"
    assert git(bare, "rev-parse", f"{branch}^") == first
    assert git(bare, "show", f"{branch}:uv.lock") == "another update"
    assert run(root, "open") == f"OK no lock change vs PR branch {gitea['url']}"
    assert len(gitea["posts"]) == 1


def test_open_skips_lock_already_on_main(repo, tmp_path, monkeypatch):
    root, bare = repo
    advance_main(tmp_path, bare)
    dirty(root)
    monkeypatch.setenv("GITEA_API", "invalid URL")
    monkeypatch.setenv("GITEA_TOKEN", TOKEN)
    assert run(root, "open") == "OK uv.lock already on origin/main"
    assert git(root, "status", "--porcelain").endswith("M uv.lock")


def test_heal_restores_merged_lock_and_allows_fast_forward(repo, tmp_path):
    root, bare = repo
    advance_main(tmp_path, bare)
    dirty(root)
    assert "would restore" in run(root, "heal", "--dry-run")
    assert (root / "uv.lock").read_bytes() == b"upgraded\n"
    # Restoring alone would leave the OLD pin in the work tree, and the 03:00 run
    # would read it, re-upgrade and rerun its claude -p eval every night until
    # someone pulled. On main, heal fast-forwards so the merged lock is in place.
    assert run(root, "heal") == (
        "HEALED uv.lock matches origin/main; restored and fast-forwarded main"
    )
    assert (root / "uv.lock").read_bytes() == b"upgraded\n"
    assert git(root, "rev-parse", "HEAD") == git(root, "rev-parse", "origin/main")
    assert git(root, "status", "--porcelain") == ""


def test_heal_off_main_restores_without_moving_branch(repo, tmp_path):
    root, bare = repo
    advance_main(tmp_path, bare)
    git(root, "switch", "-q", "-c", "feature")
    head = git(root, "rev-parse", "HEAD")
    dirty(root)
    assert run(root, "heal") == (
        "HEALED uv.lock matches origin/main; restored (not on main, no fast-forward)"
    )
    assert git(root, "rev-parse", "HEAD") == head
    assert (root / "uv.lock").read_bytes() == b"initial\n"


def test_heal_reports_refused_fast_forward(repo, tmp_path):
    root, bare = repo
    advance_main(tmp_path, bare)
    (root / "other.txt").write_bytes(b"local unpushed\n")
    git(root, "commit", "-qam", "local only")
    head = git(root, "rev-parse", "HEAD")
    dirty(root)
    assert run(root, "heal") == (
        "HEALED uv.lock matches origin/main; restored; fast-forward refused"
    )
    assert git(root, "rev-parse", "HEAD") == head


def test_staged_lock_counts_as_changed(repo, gitea):
    root, bare = repo
    dirty(root)
    git(root, "add", "uv.lock")
    assert run(root, "open") == f"OPENED {gitea['url']}"


def test_heal_leaves_unmerged_lock(repo):
    root, _ = repo
    dirty(root)
    assert run(root, "heal") == "OK uv.lock differs from origin/main; left alone"
    assert (root / "uv.lock").read_bytes() == b"upgraded\n"


def test_open_dry_run_skips_worktree_push_and_post(repo, gitea):
    root, bare = repo
    dirty(root)
    assert run(root, "open", "--dry-run").startswith("DRY RUN would push auto/uv-lock-")
    assert git(bare, "branch", "--list", "auto/*") == ""
    assert len(git(root, "worktree", "list").splitlines()) == 1
    assert not gitea["posts"]


def test_open_handles_api_failure_without_leaking_token(repo, gitea):
    root, _ = repo
    dirty(root)
    gitea["status"] = 503
    assert run(root, "open", status=1) == "FAIL Gitea GET pulls returned HTTP 503"


def test_open_cleans_up_after_rejected_push(repo, gitea):
    root, bare = repo
    hook = bare / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    dirty(root)
    assert run(root, "open", status=1) == "FAIL push rejected"
    assert len(git(root, "worktree", "list").splitlines()) == 1
    assert not gitea["posts"]
