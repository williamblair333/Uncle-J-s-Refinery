"""Exercise the lock PR workflow against real Git and a local Gitea stub."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import runpy
import subprocess
import sys
from threading import Thread
import time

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
    (root / ".gitignore").write_bytes(b"state/\n")  # as in the real repo (.gitignore:54)
    git(root, "add", "uv.lock", "other.txt", ".gitignore")
    git(root, "commit", "-m", "Initial")
    git(root, "push", "origin", "main")
    return root, bare


@pytest.fixture
def gitea(monkeypatch):
    state = {"gets": [], "posts": [], "prs": [], "status": 200, "post_status": 201,
             "redirect": False}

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
            if self.path.startswith("/leak"):
                self.respond(200, [])
            elif state["redirect"]:
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/leak")
                self.end_headers()
            elif self.headers.get("Authorization") != f"token {TOKEN}":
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
            if state["post_status"] != 201:
                self.respond(state["post_status"], {})
                return
            pr = {"head": {"ref": payload["head"]}, "base": {"ref": payload["base"]},
                  "html_url": state["url"]}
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
        "OK uv.lock matches origin/main but fast-forward refused; left as it was"
    )
    assert git(root, "rev-parse", "HEAD") == head
    assert (root / "uv.lock").read_bytes() == b"upgraded\n"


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


# ── review findings (Codex, 2026-11-30) ─────────────────────────────────────

def test_heal_leaves_staged_lock_that_is_not_on_main(repo, tmp_path):
    """Staged C, work tree B == origin/main: restoring from HEAD would lose C."""
    root, bare = repo
    advance_main(tmp_path, bare)
    dirty(root, b"staged only\n")
    git(root, "add", "uv.lock")
    dirty(root)  # work tree now equals origin/main
    assert run(root, "heal") == "OK uv.lock index differs from origin/main; left alone"
    assert git(root, "show", ":uv.lock") == "staged only"


def test_refused_fast_forward_puts_merged_lock_back(repo, tmp_path):
    """Restoring the old pin without moving main brings back the nightly re-upgrade."""
    root, bare = repo
    incoming = tmp_path / "incoming"
    git(tmp_path, "clone", str(bare), str(incoming))
    git(incoming, "config", "user.email", "t@t")
    git(incoming, "config", "user.name", "t")
    dirty(incoming)
    (incoming / "other.txt").write_bytes(b"upstream edit\n")
    git(incoming, "commit", "-qam", "lock and other")
    git(incoming, "push", "-q", "origin", "main")
    (root / "other.txt").write_bytes(b"overlapping local edit\n")
    dirty(root)
    head = git(root, "rev-parse", "HEAD")
    assert run(root, "heal") == (
        "OK uv.lock matches origin/main but fast-forward refused; left as it was"
    )
    assert (root / "uv.lock").read_bytes() == b"upgraded\n"
    assert (root / "other.txt").read_bytes() == b"overlapping local edit\n"
    assert git(root, "rev-parse", "HEAD") == head


def test_heal_skips_while_the_lockfile_lock_is_held(repo, tmp_path):
    """auto-maintain holds state/uv-lock.lock across `uv lock`; heal must not race it."""
    import fcntl
    root, bare = repo
    advance_main(tmp_path, bare)
    dirty(root)
    (root / "state").mkdir()
    with open(root / "state" / "uv-lock.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert run(root, "heal") == "SKIP uv.lock is being upgraded (lock held)"
    assert (root / "uv.lock").read_bytes() == b"upgraded\n"


def test_redirect_is_refused_so_the_token_stays_put(repo, gitea):
    root, _ = repo
    dirty(root)
    gitea["redirect"] = True
    assert run(root, "open", status=1).startswith("FAIL Gitea GET pulls returned HTTP 302")
    assert not any(p.startswith("/leak") for p in gitea["gets"])


def test_retry_after_failed_post_reuses_todays_branch(repo, gitea):
    root, bare = repo
    dirty(root)
    gitea["post_status"] = 503
    assert run(root, "open", status=1) == "FAIL Gitea POST pulls returned HTTP 503"
    time.sleep(1.1)  # a new commit timestamp, so a fresh commit can't match by hash
    gitea["post_status"] = 201
    assert run(root, "open") == f"OPENED {gitea['url']}"
    branch = gitea["posts"][-1][1]["head"]
    assert git(bare, "rev-list", "--count", f"main..{branch}") == "1"


def test_lock_pr_against_another_base_is_ignored(repo, gitea):
    root, _ = repo
    gitea["prs"].append({"head": {"ref": "auto/uv-lock-20260101"},
                         "base": {"ref": "release"}, "html_url": "http://x/release-pr"})
    dirty(root)
    assert run(root, "open") == f"OPENED {gitea['url']}"
    assert gitea["posts"][0][1]["base"] == "main"


@pytest.mark.parametrize("remote", ["upstream", "origin"])
def test_open_upstream_agit(repo, tmp_path, monkeypatch, capsys, remote):
    root, fork = repo
    upstream = tmp_path / "base.git"
    git(tmp_path, "clone", "--bare", str(fork), str(upstream))
    advance_main(tmp_path, upstream)
    fork_url = "https://git.example.test/agent-bot/repo.git"
    git(root, "remote", "set-url", "origin", fork_url)
    # Use the bare fork for transport while keeping the HTTP identity for the API.
    git(root, "config", f"url.{fork}.insteadOf", fork_url)
    git(root, "remote", "add", "upstream", str(upstream))
    if remote == "origin":
        origin_url = "https://git.example.test/base/repo.git"
        git(root, "remote", "set-url", "origin", origin_url)
        git(root, "config", f"url.{upstream}.insteadOf", origin_url)
        git(root, "remote", "remove", "upstream")
    git(upstream, "config", "receive.advertisePushOptions", "true")
    url = "http://example.test/base/repo/pulls/42"
    pulls = [{
        "head": {"ref": "agent-bot/uv-lock-20260101", "repo": {"full_name": "owner/repo"}},
        "base": {"ref": "main"},
        "html_url": "http://example.test/other-pr",
    }]
    pushes = []

    def api_request(api, token, endpoint, payload=None):
        assert api == "https://api.example.test/api/v1/repos/base/repo"
        assert token == TOKEN
        assert payload is None
        assert endpoint == "?state=open&limit=50"
        return pulls

    cli = runpy.run_path(str(SCRIPT))["main"]
    real_git = cli.__globals__["git"]

    def agit(path, *args, **kwargs):
        if args[0] != "push":
            return real_git(path, *args, **kwargs)
        assert args[:3] == ("push", remote, "HEAD:refs/for/main")
        assert args[3::2] == ("-o", "-o", "-o")
        topic, title, description = args[4::2]
        assert topic.startswith("topic=uv-lock-")
        assert title == "title=" + git(path, "log", "-1", "--format=%s")
        assert description.startswith("description=This uv.lock update")
        assert "\n" not in description
        result = real_git(path, *args, **kwargs)
        git(upstream, "update-ref", "refs/pull/42/head", "refs/for/main")
        if not pushes:
            pulls.append({"number": 42, "html_url": url, "base": {"ref": "main"},
                          # Real Gitea shape for an AGit PR: "<pusher>/<topic>" (#845: agent-bot/uv-lock-20261220).
                          "head": {"ref": "agent-bot/" + topic[6:], "repo": {"full_name": "base/repo"}}})
        else:
            assert topic == pushes[0]
        pushes.append(topic)
        return result

    monkeypatch.setitem(cli.__globals__, "git", agit)
    monkeypatch.setitem(cli.__globals__, "gitea_request", api_request)
    monkeypatch.setenv("GITEA_API", "https://api.example.test/api/v1/repos/agent-bot/repo")
    monkeypatch.setenv("GITEA_TOKEN", TOKEN)
    upstream_args = ["--upstream-repo", "base/repo"]
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "open", "--repo", str(root), *upstream_args])

    dirty(root, b"upgrade\n")
    assert cli() == 0
    assert capsys.readouterr().out.strip() == f"OPENED {url}"
    assert git(upstream, "rev-parse", "refs/for/main^") == git(upstream, "rev-parse", "main")
    assert cli() == 0
    assert capsys.readouterr().out.strip() == f"OK no lock change vs PR branch {url}"
    assert len(pushes) == 1

    dirty(root, b"new upgrade\n")
    assert cli() == 0
    assert capsys.readouterr().out.strip() == f"UPDATED {url}"
    assert len(pushes) == 2
    assert git(upstream, "show", "refs/for/main:uv.lock") == "new upgrade"


def test_open_without_upstream_uses_existing_repo_and_plain_head(repo, monkeypatch):
    root, origin = repo
    base_api = "https://api.example.test/api/v1/repos/owner/repo"
    posts = []

    def api_request(api, token, endpoint, payload=None):
        assert api == base_api
        assert token == TOKEN
        if payload is None:
            assert endpoint == "?state=open&limit=50"
            return []
        assert endpoint == ""
        posts.append(payload)
        return {"html_url": "https://example.test/lock-pr"}

    cli = runpy.run_path(str(SCRIPT))["main"]
    monkeypatch.setitem(cli.__globals__, "gitea_request", api_request)
    monkeypatch.setenv("GITEA_API", base_api)
    monkeypatch.setenv("GITEA_TOKEN", TOKEN)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "open", "--repo", str(root)])

    dirty(root)
    assert cli() == 0
    [payload] = posts
    branch = payload["head"]
    assert branch.startswith("auto/uv-lock-")
    assert payload["base"] == "main"
    assert git(origin, "show", f"{branch}:uv.lock") == "upgraded"
