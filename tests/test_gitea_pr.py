"""Tests for scripts/gitea_pr.py using a scriptable local HTTP server."""

from __future__ import annotations

import http.server
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse

import pytest
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "gitea_pr.py"
SECRET_TOKEN = "tok-SECRET-123"
OLD_TOKEN = "tok-retired-456"
NEW_TOKEN = "tok-replacement-789"
THIRD_TOKEN = "tok-next-012"
PR_PATH = "/api/v1/repos/o/r/pulls/1"
STATUS_PATH = "/api/v1/repos/o/r/commits/abc123/status"
BASE_PATH = "/api/v1/repos/o/r/branches/main"
MERGE_PATH = f"{PR_PATH}/merge"
NO_STATUSES = {"state": "pending", "total_count": 0, "statuses": None}
RUNNING = {"state": "pending", "total_count": 1, "statuses": [{"context": "build", "status": "pending"}]}


@dataclass
class RecordedRequest:
    method: str
    path: str
    auth: str | None
    body: Any


@dataclass
class FakeGiteaState:
    pr_responses: list[dict[str, Any]] = field(default_factory=list)
    status_responses: list[dict[str, Any]] = field(default_factory=list)
    context_response: tuple[int, Any] = (503, None)
    contents_responses: dict[str, tuple[int, Any]] = field(default_factory=dict)
    branch_shas: dict[str, str] = field(default_factory=lambda: {"main": "base123"})
    branch_responses: dict[str, list[tuple[int, Any]]] = field(default_factory=dict)
    tree_responses: dict[str, tuple[int, Any]] = field(default_factory=lambda: {
        sha: (200, {"tree": [], "truncated": False}) for sha in ("base123", "abc123")
    })
    open_pulls: list[dict[str, Any]] = field(default_factory=list)
    compare_response: dict[str, Any] = field(default_factory=lambda: {"total_commits": 1})
    created_pr: dict[str, Any] = field(default_factory=lambda: {"number": 42})
    merge_code: int = 200
    merge_body: dict[str, Any] = field(default_factory=lambda: {"merged": True})
    merge_responses: list[tuple[int, dict[str, Any]]] = field(default_factory=list)
    compare_delay: float = 0.0
    pr_delays: list[float] = field(default_factory=list)  # one per PR GET, in order; past the end, none
    status_delays: list[float] = field(default_factory=list)
    get_auth_errors: dict[tuple[str, str], int] = field(default_factory=dict)
    merge_delay: float = 0.0
    requests: list[RecordedRequest] = field(default_factory=list)
    _pr_idx: int = 0
    _status_idx: int = 0

    def next_pr(self) -> dict[str, Any]:
        if not self.pr_responses:
            return {
                "number": 1, "state": "open", "mergeable": True, "merged": False,
                "base": {"ref": "main"}, "head": {"sha": "abc123"},
            }
        idx = min(self._pr_idx, len(self.pr_responses) - 1)
        self._pr_idx += 1
        return self.pr_responses[idx]

    def next_status(self) -> dict[str, Any]:
        if not self.status_responses:
            return NO_STATUSES
        idx = min(self._status_idx, len(self.status_responses) - 1)
        self._status_idx += 1
        return self.status_responses[idx]


class FakeGiteaServer:
    """Thread-backed fake Gitea HTTP server bound to 127.0.0.1:0."""

    def __init__(self, state: FakeGiteaState) -> None:
        self.state = state

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, payload: Any) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> Any:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    return None
                raw = self.rfile.read(length).decode("utf-8")
                return json.loads(raw)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                state.requests.append(
                    RecordedRequest("GET", self.path, self.headers.get("Authorization"), None)
                )
                auth_error = state.get_auth_errors.get((parsed.path, self.headers.get("Authorization", "")))
                if auth_error:
                    self._send_json(auth_error, {"message": "unauthorized"})
                    return
                if parsed.path == "/api/v1/repos/o/r":
                    self._send_json(200, {"default_branch": "main"})
                elif parsed.path.startswith("/api/v1/repos/o/r/contents/"):
                    if urllib.parse.parse_qs(parsed.query) == {"ref": ["main"]}:
                        directory = parsed.path.removeprefix("/api/v1/repos/o/r/contents/")
                        self._send_json(*state.contents_responses.get(directory, (404, {"message": "not found"})))
                    else:
                        self._send_json(400, {"message": "expected ref=main"})
                elif "/compare/" in parsed.path:
                    if state.compare_delay > 0:
                        time.sleep(state.compare_delay)
                    self._send_json(200, state.compare_response)
                elif parsed.path == "/api/v1/repos/o/r/pulls" and "state=open" in parsed.query:
                    self._send_json(200, state.open_pulls)
                elif parsed.path.startswith("/api/v1/repos/o/r/pulls/"):
                    if state.pr_delays:
                        time.sleep(state.pr_delays.pop(0))
                    self._send_json(200, state.next_pr())
                elif parsed.path.startswith("/api/v1/repos/o/r/commits/") and parsed.path.endswith("/status"):
                    if state.status_delays:
                        time.sleep(state.status_delays.pop(0))
                    self._send_json(200, state.next_status())
                elif parsed.path == STATUS_PATH + "es":
                    self._send_json(*state.context_response)
                elif parsed.path.startswith("/api/v1/repos/o/r/branches/"):
                    ref = urllib.parse.unquote(parsed.path.removeprefix("/api/v1/repos/o/r/branches/"))
                    sha = state.branch_shas.get(ref)
                    responses = state.branch_responses.get(ref)
                    if responses:
                        self._send_json(*responses.pop(0))
                    elif sha:
                        self._send_json(200, {"name": ref, "commit": {"id": sha}})
                    else:
                        self._send_json(404, {"message": "branch not found"})
                elif parsed.path.startswith("/api/v1/repos/o/r/git/trees/"):
                    sha = parsed.path.removeprefix("/api/v1/repos/o/r/git/trees/")
                    if urllib.parse.parse_qs(parsed.query) == {"recursive": ["true"]}:
                        self._send_json(*state.tree_responses.get(sha, (404, {"message": "tree not found"})))
                    else:
                        self._send_json(400, {"message": "expected recursive=true"})
                else:
                    self._send_json(404, {"message": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                body = self._read_json()
                state.requests.append(
                    RecordedRequest("POST", self.path, self.headers.get("Authorization"), body)
                )
                if self.path == "/api/v1/repos/o/r/pulls":
                    self._send_json(201, state.created_pr)
                elif self.path.startswith("/api/v1/repos/o/r/pulls/") and self.path.endswith("/merge"):
                    if state.merge_delay:
                        time.sleep(state.merge_delay)
                    if state.merge_responses:
                        self._send_json(*state.merge_responses.pop(0))
                    else:
                        self._send_json(state.merge_code, state.merge_body)
                else:
                    self._send_json(404, {"message": "not found"})

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self) -> "FakeGiteaServer":
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2)


_DEFAULT_CWD: Path | None = None


def _init_git_repo_with_origin(root: Path, files: dict[str, str] | None = None) -> Path:
    """Create a bare origin repo (branch main) and a clean clone with an initial commit."""
    bare = root / "origin.git"
    clone = root / "clone"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(bare), str(clone)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=clone, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=clone, check=True, capture_output=True)
    for rel_path, content in {"README.md": "init\n", **(files or {})}.items():
        target = clone / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        subprocess.run(["git", "add", rel_path], cwd=clone, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=clone, check=True, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=clone, check=True, capture_output=True)
    return clone


@pytest.fixture(scope="module", autouse=True)
def _default_repo_cwd(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """Provide a clean temp clone as default cwd so existing tests don't depend on caller cwd."""
    global _DEFAULT_CWD
    _DEFAULT_CWD = _init_git_repo_with_origin(tmp_path_factory.mktemp("default_repo"))
    _git(_DEFAULT_CWD, "branch", "feat/x")
    yield
    _DEFAULT_CWD = None


def _git(clone: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=clone, check=True, capture_output=True)


def _make_repo_with_branch(
    tmp_path: Path, files: dict[str, str], branch: str = "feat/x",
    *, base_files: dict[str, str] | None = None,
) -> tuple[Path, str]:
    """Create a bare origin + clone, switch to branch, commit files, return (clone, head_sha)."""
    clone = _init_git_repo_with_origin(tmp_path, base_files)
    subprocess.run(["git", "checkout", "-b", branch], cwd=clone, check=True, capture_output=True)
    for rel_path, content in files.items():
        target = clone / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        subprocess.run(["git", "add", rel_path], cwd=clone, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "branch change"], cwd=clone, check=True, capture_output=True)
    head_proc = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=clone, check=True, capture_output=True, text=True
    )
    return clone, head_proc.stdout.strip()


def run_cli(
    server: FakeGiteaServer,
    *cli_args: str,
    cwd: Path | None = None,
    extra_env: dict[str, str] | None = None,
    expect_requests: bool = True,
    script_path: Path = SCRIPT_PATH,
) -> subprocess.CompletedProcess[str]:
    """Run scripts/gitea_pr.py as a subprocess and verify secret hygiene."""
    env = os.environ.copy()
    env["GITEA_URL"] = server.base_url
    env["GITEA_REPO"] = "o/r"
    env["GITEA_TOKEN"] = SECRET_TOKEN
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [sys.executable, str(script_path), *cli_args],
        cwd=cwd or _DEFAULT_CWD,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    for token in (SECRET_TOKEN, OLD_TOKEN, NEW_TOKEN, THIRD_TOKEN):
        assert token not in proc.stdout
        assert token not in proc.stderr
    if expect_requests:
        assert server.state.requests
    if env["GITEA_TOKEN"]:
        assert all(req.auth == f"token {env['GITEA_TOKEN']}" for req in server.state.requests)
    return proc


def test_open_gates_use_published_commit(tmp_path, monkeypatch):
    from types import SimpleNamespace
    clone, sha = _make_repo_with_branch(tmp_path, {"change": "x"})
    _git(clone, "push", "origin", "feat/x")
    _git(clone, "checkout", "main")
    monkeypatch.chdir(clone)
    pr = _gitea_pr_module()
    heads = []
    monkeypatch.setattr(pr, "_check_clean_machine_gate", lambda base, head: (True, heads.append(head)))
    monkeypatch.setattr(pr, "_check_runbook_gate", lambda args, base, head: (False, heads.append(head)))
    pr.cmd_open(SimpleNamespace(head="feat/x", base="main"), "", "", "")
    assert heads == [sha, sha]


def test_open_refuses_unpushed_change(tmp_path, open_runbook):
    clone, _ = _make_repo_with_branch(tmp_path, {"change": "x"})
    _git(clone, "push", "origin", "feat/x")
    _git(clone, "commit", "--allow-empty", "-m", "local")
    proc, posts = open_runbook(clone)
    assert proc.returncode and not posts
    assert "push first" in proc.stdout + proc.stderr


def test_open_refuses_zero_commits() -> None:
    state = FakeGiteaState(compare_response={"total_commits": 0})
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "open", "--head", "feat/x", "--title", "T", "--body", "B")
    assert proc.returncode == 1
    assert "no commits ahead" in proc.stdout
    assert not any(r.method == "POST" and r.path.endswith("/pulls") for r in state.requests)


def test_open_refuses_duplicate_head() -> None:
    state = FakeGiteaState(
        compare_response={"total_commits": 2},
        open_pulls=[{"number": 7, "head": {"ref": "feat/x"}}],
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "open", "--head", "feat/x", "--title", "T", "--body", "B")
    assert proc.returncode == 1
    assert not any(r.method == "POST" and r.path.endswith("/pulls") for r in state.requests)


def test_open_succeeds_and_prints_number() -> None:
    state = FakeGiteaState(
        compare_response={"total_commits": 3},
        open_pulls=[{"number": 7, "head": {"ref": "other-branch"}}],
        created_pr={"number": 99},
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "open", "--head", "feat/x", "--title", "My PR", "--body", "Details")
    assert proc.returncode == 0
    assert "99" in proc.stdout


@pytest.mark.parametrize("duplicate", [False, True])
def test_open_fork_head_is_resolved_on_origin_and_sent_to_upstream(tmp_path, duplicate, open_runbook):
    clone, _ = _make_repo_with_branch(tmp_path, {"README.md": "guidance\n"})
    upstream = tmp_path / "upstream.git"
    _git(clone, "clone", "--bare", str(tmp_path / "origin.git"), str(upstream))
    _git(clone, "remote", "add", "upstream", str(upstream))
    _git(clone, "push", "origin", "feat/x")
    _git(clone, "switch", "main")
    _git(clone, "branch", "-D", "feat/x")

    owner = "agent-bot" if duplicate else "other-owner"
    pulls = [{"number": 7, "head": {"ref": "feat/x", "repo": {"full_name": f"{owner}/r"}}}]
    proc, posts = open_runbook(clone, head="agent-bot:feat/x", open_pulls=pulls)

    if duplicate:
        assert proc.returncode == 1
        assert "open PR already exists" in proc.stdout
        assert not posts
    else:
        assert proc.returncode == 0, proc.stdout + proc.stderr
        [post] = posts
        assert post.path == "/api/v1/repos/o/r/pulls"
        assert post.body["head"] == "agent-bot:feat/x"
        assert post.body["base"] == "main"


def test_open_fork_checks_install_files_in_pushed_head(tmp_path, open_runbook):
    clone, _ = _make_repo_with_branch(tmp_path, {".claude/settings.json": "{}\n"})
    _git(clone, "remote", "add", "upstream", str(tmp_path / "origin.git"))
    _git(clone, "push", "origin", "feat/x")
    _git(clone, "switch", "main")

    proc, posts = open_runbook(clone, head="agent-bot:feat/x")

    assert proc.returncode == 1
    assert "no passing clean-machine gate" in proc.stdout
    assert not posts


def test_merge_success_pins_head_commit_id() -> None:
    state = FakeGiteaState(
        pr_responses=[{"number": 10, "state": "open", "mergeable": True, "head": {"sha": "deadbeef"}}],
        status_responses=[{"state": "success"}],
        merge_code=200,
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "10")
    assert proc.returncode == 0
    merge_posts = [r for r in state.requests if r.method == "POST" and r.path.endswith("/merge")]
    assert len(merge_posts) == 1
    assert merge_posts[0].body == {
        "Do": "merge",
        "head_commit_id": "deadbeef",
        "MergeMessageField": "Merged-by: gitea_pr.py",
    }


def test_merge_post_carries_gitea_pr_marker() -> None:
    state = FakeGiteaState(
        pr_responses=[{"number": 10, "state": "open", "mergeable": True, "head": {"sha": "deadbeef"}}],
        status_responses=[{"state": "success"}],
        merge_code=200,
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "10")
    assert proc.returncode == 0
    merge_posts = [r for r in state.requests if r.method == "POST" and r.path.endswith("/merge")]
    assert len(merge_posts) == 1
    assert merge_posts[0].body.get("MergeMessageField") == "Merged-by: gitea_pr.py"


def test_merge_ci_failure_exits_1_without_merge_post() -> None:
    state = FakeGiteaState(
        pr_responses=[{"number": 11, "state": "open", "mergeable": True, "head": {"sha": "deadbeef"}}],
        status_responses=[{"state": "failure"}],
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "11")
    assert proc.returncode == 1
    assert "STOP" in proc.stdout
    assert not any(r.method == "POST" and r.path.endswith("/merge") for r in state.requests)


@pytest.mark.parametrize("status", [{"state": ""}, {"state": "", "statuses": None, "total_count": 0}, {}])
def test_merge_without_any_ci_result_is_refused(status: dict) -> None:
    """Right after a push the head has no status yet: merging then would skip CI and the --no-ci rules."""
    state = FakeGiteaState(
        pr_responses=[{"number": 11, "state": "open", "mergeable": True, "head": {"sha": "deadbeef"}}],
        status_responses=[status],
        merge_code=200,
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "11")
    assert proc.returncode == 1
    assert "STOP" in proc.stdout and "--no-ci" in proc.stdout
    assert not any(r.method == "POST" and r.path.endswith("/merge") for r in state.requests)


def _git(root: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True, env=env).stdout.strip()


def publish_no_ci_list(script: Path, text: str | None, *, fetch: bool = True) -> None:
    """Commit the --no-ci list in the script's checkout; fetch=True also moves origin/main to it (merged + fetched)."""
    root = script.parent.parent
    config = root / "config" / "gitea-no-ci-repos.txt"
    if text is None:
        _git(root, "rm", "-q", "config/gitea-no-ci-repos.txt")
    else:
        config.write_text(text, encoding="utf-8")
        _git(root, "add", "config/gitea-no-ci-repos.txt")
    _git(root, "commit", "-q", "--allow-empty", "-m", "list")
    if fetch:
        _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")


@pytest.fixture
def no_ci_script(tmp_path: Path) -> Path:
    script = tmp_path / "scripts" / SCRIPT_PATH.name
    script.parent.mkdir()
    shutil.copyfile(SCRIPT_PATH, script)
    (tmp_path / "config").mkdir()
    _git(tmp_path, "init", "-q", "-b", "main")
    publish_no_ci_list(script, "o/r\n")
    return script


@pytest.mark.parametrize("allowlist", [None, "# o/r\n\nother/repo\n"], ids=["missing", "unlisted"])
def test_merge_no_ci_requires_listed_repo(no_ci_script: Path, allowlist: str | None) -> None:
    publish_no_ci_list(no_ci_script, allowlist)
    state = FakeGiteaState()
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    if allowlist is None:   # no list on origin/main: fail closed
        assert "STOP: could not read config/gitea-no-ci-repos.txt from origin/main" in proc.stdout
    else:
        assert "STOP: --no-ci is not allowed for o/r; add it to config/gitea-no-ci-repos.txt" in proc.stdout
    assert [(r.method, r.path) for r in state.requests] == [("GET", "/api/v1/repos/o/r/pulls/1")]


def test_merge_no_ci_repo_allowlist_entries() -> None:
    config = SCRIPT_PATH.parent.parent / "config" / "gitea-no-ci-repos.txt"
    entries = {line.partition("#")[0].strip() for line in config.read_text(encoding="utf-8").splitlines()}
    # autark runs CI on main since 2026-12-30, so its merges must wait for it.
    assert "bill/autark" not in entries
    # qf-voice has required QF review checks since 2026-12-10, so merges must wait for CI.
    assert "bill/qf-voice" not in entries
    # gitea-infra runs CI on trunk since 2026-12-29, so its merges must wait for it too.
    assert "bill/gitea-infra" not in entries
    # Two repos that merged --no-ci before 12-18 stay listed (bill/me #800, mtw2).
    assert {"bill/mtw2", "bill/me"} <= entries


# 12-18: bill/me #12 merged with --no-ci through an unmerged worktree's widened list. The list counts only as
# committed on origin/main of the script's checkout.
@pytest.mark.parametrize("how", ["uncommitted", "committed-not-on-origin-main"])
def test_merge_no_ci_ignores_unmerged_list_edits(no_ci_script: Path, how: str) -> None:
    publish_no_ci_list(no_ci_script, "other/repo\n")
    config = no_ci_script.parent.parent / "config" / "gitea-no-ci-repos.txt"
    if how == "uncommitted":
        config.write_text("other/repo\no/r\n", encoding="utf-8")
    else:
        publish_no_ci_list(no_ci_script, "other/repo\no/r\n", fetch=False)
    state = FakeGiteaState(status_responses=[NO_STATUSES])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert "STOP: --no-ci is not allowed for o/r" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_no_ci_stops_without_origin_main(no_ci_script: Path) -> None:
    _git(no_ci_script.parent.parent, "update-ref", "-d", "refs/remotes/origin/main")
    state = FakeGiteaState(status_responses=[NO_STATUSES])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert "STOP: could not read config/gitea-no-ci-repos.txt from origin/main" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_no_ci_ignores_caller_git_dir(no_ci_script: Path, tmp_path: Path) -> None:
    # A GIT_DIR in the caller's environment must not point the list read at another repository.
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q", "-b", "main")
    state = FakeGiteaState(status_responses=[NO_STATUSES])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script,
                       extra_env={"GIT_DIR": str(other / ".git")})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "CI was skipped because the PR base and head have no workflows" in proc.stdout


@pytest.mark.parametrize(
    ("second_response", "stop_message"),
    [
        ((200, {"commit": {"id": "newbase123"}}), "base main moved from base123 to newbase during the check; run again"),
        ((500, {"message": "server error"}), "could not recheck base main: HTTP 500"),
    ],
    ids=["moved", "read-error"],
)
def test_merge_no_ci_rechecks_base(
    no_ci_script: Path, second_response: tuple[int, Any], stop_message: str,
) -> None:
    state = FakeGiteaState(branch_responses={
        "main": [(200, {"commit": {"id": "base123"}}), second_response],
    })
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert f"STOP: {stop_message}" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


@pytest.mark.parametrize("repo_entry", ["o/r", "O/R"], ids=["exact-case", "mixed-case"])
def test_merge_no_ci_merges_with_null_statuses(no_ci_script: Path, repo_entry: str) -> None:
    publish_no_ci_list(no_ci_script, f"# Repositories allowed to skip CI\n\n  {repo_entry}  # opt-in\n")
    state = FakeGiteaState(status_responses=[NO_STATUSES])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "CI was skipped because the PR base and head have no workflows" in proc.stdout
    assert [(r.method, r.path) for r in state.requests][-4:] == [
        ("GET", "/api/v1/repos/o/r/commits/abc123/status"),
        ("GET", "/api/v1/repos/o/r/commits/abc123/status"),
        ("GET", "/api/v1/repos/o/r/branches/main"),
        ("POST", "/api/v1/repos/o/r/pulls/1/merge"),
    ]
    merge_posts = [r for r in state.requests if r.method == "POST" and r.path.endswith("/merge")]
    assert len(merge_posts) == 1
    assert merge_posts[0].body == {
        "Do": "merge",
        "head_commit_id": "abc123",
        "MergeMessageField": "Merged-by: gitea_pr.py",
    }


def _workflow_tree(path: str) -> tuple[int, Any]:
    return 200, {"tree": [{"path": path, "type": "blob"}], "truncated": False}


@pytest.mark.parametrize(
    ("directory", "filename"),
    [(".gitea/workflows", "ci.yml"), (".github/workflows", "ci.yaml")],
)
def test_merge_no_ci_refuses_workflow(no_ci_script: Path, directory: str, filename: str) -> None:
    state = FakeGiteaState(contents_responses={directory: (200, [{"name": filename, "type": "file"}])})
    state.tree_responses["base123"] = _workflow_tree(f"{directory}/{filename}")
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert f"STOP: workflows found at {directory}/{filename}" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_no_ci_refuses_pending_head_status(no_ci_script: Path) -> None:
    state = FakeGiteaState(
        status_responses=[{"state": "pending", "total_count": 1, "statuses": [{"status": "pending"}]}],
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert "STOP: head has 1 CI status" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_no_ci_refuses_workflow_lookup_error(no_ci_script: Path) -> None:
    state = FakeGiteaState(contents_responses={".github/workflows": (500, {"message": "server error"})})
    state.tree_responses["base123"] = (500, {"message": "server error"})
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert "STOP: could not check workflows: HTTP 500" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


@pytest.mark.parametrize("resolve_ref", [False, True], ids=["branch-404", "tree-404"])
def test_merge_no_ci_refuses_unreadable_base_ref(no_ci_script: Path, resolve_ref: bool) -> None:
    state = FakeGiteaState(pr_responses=[{
        "state": "open", "base": {"ref": "release/missing"}, "head": {"sha": "abc123"},
    }])
    expected_path = "/branches/release/missing"
    if resolve_ref:
        state.branch_shas["release/missing"] = "missing123"
        expected_path = "/git/trees/missing123?recursive=true"
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert f"STOP: could not check workflows: HTTP 404 on /api/v1/repos/o/r{expected_path}" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_no_ci_refuses_nested_workflow_on_pr_base(no_ci_script: Path) -> None:
    path = ".gitea/workflows/ci/test.yml"
    state = FakeGiteaState(
        pr_responses=[{"state": "open", "base": {"ref": "release/next"}, "head": {"sha": "abc123"}}],
        contents_responses={".gitea/workflows": (200, [{"name": "ci", "type": "dir"}])},
    )
    state.branch_shas["release/next"] = "release123"
    state.tree_responses["release123"] = _workflow_tree(path)
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert f"STOP: workflows found at {path} on release/next" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_no_ci_refuses_workflow_only_on_pr_head(no_ci_script: Path) -> None:
    path = ".gitea/workflows/new.yml"
    state = FakeGiteaState()
    state.tree_responses["abc123"] = _workflow_tree(path)
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert f"STOP: workflows found at {path} on abc123" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


@pytest.mark.parametrize("path", [
    ".woodpecker.yml", ".woodpecker.yaml", ".woodpecker/pipeline.yml",
    ".drone.yml", ".forgejo/workflows/ci.yaml", ".gitea/scoped_workflows/ci.yml",
])
def test_merge_no_ci_refuses_additional_ci_locations(no_ci_script: Path, path: str) -> None:
    state = FakeGiteaState()
    state.tree_responses["base123"] = _workflow_tree(path)
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert f"STOP: workflows found at {path}" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_no_ci_refuses_truncated_tree(no_ci_script: Path) -> None:
    state = FakeGiteaState()
    state.tree_responses["base123"] = (200, {"tree": [], "truncated": True})
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert "STOP: could not check workflows: truncated git tree for base123" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_no_ci_refuses_status_appearing_before_post(no_ci_script: Path) -> None:
    state = FakeGiteaState(status_responses=[
        NO_STATUSES, {"state": "pending", "total_count": 1, "statuses": [{"status": "pending"}]},
    ])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert [r.path for r in state.requests].count("/api/v1/repos/o/r/commits/abc123/status") == 2
    assert "STOP: head has 1 CI status" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_when_ready_no_ci_merges_no_ci_pr(no_ci_script: Path) -> None:
    state = FakeGiteaState(pr_responses=[
        {"state": "open", "mergeable": False, "base": {"ref": "main"}, "head": {"sha": "abc123"}},
        {"state": "open", "mergeable": True, "base": {"ref": "main"}, "head": {"sha": "abc123"}},
    ])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(
            srv, "merge-when-ready", "1", "--no-ci", "--interval", "0", "--deadline", "2",
            expect_requests=False, script_path=no_ci_script,
        )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    paths = [r.path for r in state.requests]
    assert paths[:2] == ["/api/v1/repos/o/r/pulls/1"] * 2
    assert paths[-4:] == ["/api/v1/repos/o/r/commits/abc123/status"] * 2 + [
        "/api/v1/repos/o/r/branches/main",
        "/api/v1/repos/o/r/pulls/1/merge",
    ]


def test_merge_when_ready_no_ci_refuses_workflow_on_second_pr(no_ci_script: Path) -> None:
    state = FakeGiteaState(pr_responses=[
        {"state": "open", "mergeable": True, "base": {"ref": "main"}, "head": {"sha": "abc123"}},
        {"state": "open", "mergeable": True, "base": {"ref": "main"}, "head": {"sha": "def456"}},
    ])
    state.tree_responses["def456"] = _workflow_tree(".gitea/workflows/ci.yml")
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "1", "2", "--no-ci", expect_requests=False, script_path=no_ci_script)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "STOP: workflows found at .gitea/workflows/ci.yml on def456" in proc.stdout
    assert [r.path for r in state.requests if r.method == "POST"] == ["/api/v1/repos/o/r/pulls/1/merge"]


def test_merge_without_no_ci_refuses_pending_even_with_zero_statuses() -> None:
    state = FakeGiteaState(status_responses=[NO_STATUSES])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1")
    assert proc.returncode == 1
    assert "STOP: no CI reported for this head" in proc.stdout
    assert "pending" not in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_still_says_pending_when_a_check_is_running() -> None:
    state = FakeGiteaState(status_responses=[RUNNING])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1")
    assert proc.returncode == 1
    assert "STOP: CI state is pending" in proc.stdout


def test_merge_405_while_open_exits_1_with_405_in_output() -> None:
    state = FakeGiteaState(
        pr_responses=[
            {"number": 12, "state": "open", "mergeable": True, "merged": False, "head": {"sha": "abc123"}},
            {"number": 12, "state": "open", "mergeable": False, "merged": False, "head": {"sha": "abc123"}},
        ],
        status_responses=[{"state": "success"}],
        merge_code=405,
        merge_body={"message": "Pull request is not mergeable"},
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "12")
    assert proc.returncode == 1
    assert "405" in proc.stdout


def test_merge_405_reread_merged_exits_0_already_merged() -> None:
    state = FakeGiteaState(
        pr_responses=[
            {"number": 13, "state": "open", "mergeable": True, "merged": False, "head": {"sha": "abc123"}},
            {"number": 13, "state": "closed", "mergeable": False, "merged": True, "head": {"sha": "abc123"}},
        ],
        status_responses=[{"state": "success"}],
        merge_code=405,
        merge_body={"message": "Pull request already merged"},
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "13")
    assert proc.returncode == 0
    assert "already merged" in proc.stdout


@pytest.mark.parametrize(
    ("messages", "pr_after", "exit_code", "post_count", "output"),
    [
        (["Please TRY AGAIN LATER", None], {}, 0, 2, "merged PR #1"),
        (["Please try again later"], {"state": "closed", "merged": True}, 0, 1, "merge landed despite"),
        (["Changed protected files"], {}, 1, 1, "HTTP 405"),
        (["Please try again later"] * 4, {}, 1, 4, "STOP: Gitea still busy after 3 retries"),
        (["Please try again later"], {"head": {"sha": "new-sha"}}, 1, 1, "head changed"),
        (["Please try again later"], {"state": "closed"}, 1, 1, "closed without merging"),
        # q90: a conflicted PR gets the same 405; it's a conflict, not a busy server (#732).
        (["Please try again later"], {"mergeable": False}, 1, 1,
         "STOP: conflict: PR #1 can't merge (mergeable=false); rebase onto origin/main"),
    ],
    ids=["retries", "already-landed", "protected-files", "exhausted", "head-changed", "closed", "conflict"],
)
@pytest.mark.parametrize("command", ["merge", "merge-when-ready"])
def test_merge_busy_reply(
    command: str,
    messages: list[str | None],
    pr_after: dict[str, Any],
    exit_code: int,
    post_count: int,
    output: str,
) -> None:
    open_pr = {"number": 1, "state": "open", "mergeable": True, "merged": False, "head": {"sha": "abc123"}}
    state = FakeGiteaState(
        pr_responses=[open_pr, {**open_pr, **pr_after}],
        status_responses=[{"state": "success"}],
        merge_responses=[
            (405, {"message": message}) if message is not None else (200, {"merged": True})
            for message in messages
        ],
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, command, "1", extra_env={"GITEA_BUSY_PAUSE": "0"})

    assert proc.returncode == exit_code
    assert output in proc.stdout
    posts = [req for req in state.requests if req.method == "POST"]
    assert [req.body for req in posts] == [
        {
            "Do": "merge",
            "head_commit_id": "abc123",
            "MergeMessageField": "Merged-by: gitea_pr.py",
        }
    ] * post_count
    retry_notes = [line for line in proc.stdout.splitlines() if line.startswith("merge retried")]
    assert retry_notes == (
        [f"merge retried {post_count - 1} time(s) after Gitea said try again later"] if post_count > 1 else []
    )
    pr_reads = [req for req in state.requests if req.path == "/api/v1/repos/o/r/pulls/1"]
    assert len(pr_reads) == 1 + sum(message is not None for message in messages)


@pytest.mark.parametrize("ci_state", ["failure", "error", "warning"])
def test_merge_when_ready_stops_before_next_pr_on_failed_ci(ci_state: str) -> None:
    state = FakeGiteaState(
        status_responses=[{"state": ci_state}, {"state": "success"}],
        context_response=(200, [
            {"context": "tests", "status": ci_state},
            {"context": "lint", "status": "warning"},
            {"context": "build", "status": "success"},
            {"context": "build", "status": "failure"},
        ]),
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "1", "2", "--interval", "0", "--deadline", "60")
    assert proc.returncode == 1
    assert proc.stdout.strip() == f"PR #1: CI {ci_state}: tests, lint"
    assert [(r.method, r.path) for r in state.requests] == [
        ("GET", PR_PATH), ("GET", STATUS_PATH), ("GET", STATUS_PATH + "es"),
    ]


@pytest.mark.parametrize("ci_state", ["failure", "success"])
def test_merge_when_ready_polls_pending_until_ci_finishes(ci_state: str) -> None:
    state = FakeGiteaState(status_responses=[
        {"state": "pending"},
        {"state": ci_state, "statuses": [{"context": "build", "status": ci_state}]},
        {"state": "success"},
    ])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "1", "--interval", "0", "--deadline", "60")
    assert sum(r.path == STATUS_PATH for r in state.requests) == 2
    posts = [r.path for r in state.requests if r.method == "POST"]
    if ci_state == "failure":
        assert proc.returncode == 1
        assert proc.stdout.strip() == "PR #1: CI failure: build"
        assert posts == []
    else:
        assert proc.returncode == 0
        assert posts == [MERGE_PATH]


def test_merge_when_ready_reports_failure_even_when_contexts_unavailable() -> None:
    state = FakeGiteaState(status_responses=[{"state": "failure"}, {"state": "success"}])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "1", "--interval", "0")
    assert proc.returncode == 1
    assert proc.stdout.strip() == "PR #1: CI failure"
    assert not any(r.method == "POST" for r in state.requests)


def test_merge_when_ready_polls_through_unmergeable_then_merges() -> None:
    state = FakeGiteaState(
        pr_responses=[
            {"number": 14, "state": "open", "mergeable": False, "head": {"sha": "sha14"}},
            {"number": 14, "state": "open", "mergeable": True, "head": {"sha": "sha14"}},
        ],
        status_responses=[{"state": "success"}, {"state": "success"}],
        merge_code=200,
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "14", "--interval", "0")
    assert proc.returncode == 0
    pr_gets = [r for r in state.requests if r.method == "GET" and r.path == "/api/v1/repos/o/r/pulls/14"]
    assert len(pr_gets) == 2
    merge_posts = [r for r in state.requests if r.method == "POST" and r.path.endswith("/merge")]
    assert len(merge_posts) == 1


def test_wait_ci_deadline_0_exits_1() -> None:
    state = FakeGiteaState(status_responses=[{"state": "pending"}])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "wait-ci", "sha999", "--deadline", "0")
    assert proc.returncode == 1
    assert "DEADLINE" in proc.stdout


@pytest.mark.parametrize("command, prefix", [
    (("wait-ci", "sha999"), "DEADLINE"), (("merge-when-ready", "1"), "DEADLINE waiting for PR #1"),
])
@pytest.mark.parametrize("status, suffix", [(NO_STATUSES, ": no CI reported"), (RUNNING, "")])
def test_a_deadline_says_when_no_ci_was_ever_reported(
        command: tuple[str, ...], prefix: str, status: dict, suffix: str) -> None:
    # 2026-12-28: Gitea answers "pending" for a commit nothing has reported on, so a repo without CI
    # looked like a CI run that never finished.
    state = FakeGiteaState(status_responses=[status])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, *command, "--deadline", "0")
    assert proc.returncode == 1
    assert prefix + suffix in proc.stdout.splitlines()


@pytest.mark.parametrize("ci_state, code", [("success", 0), ("failure", 1), ("error", 1), ("warning", 1)])
def test_wait_ci_exit_code_matches_the_state(ci_state: str, code: int) -> None:
    # f23 (2026-12-12): wait-ci printed "failure" and exited 0, so `wait-ci && merge` trusted a red CI.
    state = FakeGiteaState(status_responses=[{"state": ci_state}])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "wait-ci", "sha1", "--interval", "0", "--deadline", "5")
    assert proc.stdout.splitlines()[0] == ci_state
    assert proc.returncode == code


def test_a_timeout_is_a_clean_error_not_a_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITEA_TIMEOUT", "0.5")
    state = FakeGiteaState(compare_delay=2.0)
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "open", "--head", "feat/x", "--title", "T", "--body", "B")
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr
    assert "request failed on" in proc.stderr
    assert "TimeoutError" in proc.stderr or "timed out" in proc.stderr


def test_gate_allows_docs_and_scripts_without_report(tmp_path: Path) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"docs/x.md": "hi\n", "scripts/y.py": "pass\n"})
    state = FakeGiteaState(compare_response={"total_commits": 1}, created_pr={"number": 42})
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "open", "--head", "feat/x", "--title", "T", "--body", "B", cwd=clone)
    assert proc.returncode == 0
    assert "42" in proc.stdout
    assert any(r.method == "POST" and r.path.endswith("/pulls") for r in state.requests)


def test_gate_refuses_install_sh_without_report(tmp_path: Path) -> None:
    clone, head_sha = _make_repo_with_branch(tmp_path, {"install.sh": "#!/bin/sh\n"})
    state = FakeGiteaState(compare_response={"total_commits": 1}, created_pr={"number": 42})
    with FakeGiteaServer(state) as srv:
        proc = run_cli(
            srv,
            "open",
            "--head",
            "feat/x",
            "--title",
            "T",
            "--body",
            "B",
            cwd=clone,
            expect_requests=False,
        )
    assert proc.returncode == 1
    assert (
        f"refusing: this branch changes install, hook or settings files (install.sh) "
        f"and has no passing clean-machine gate for {head_sha[:7]}."
    ) in proc.stdout
    assert "Run: python3 features/product-quality/first_run_gate.py ., then open again." in proc.stdout
    assert "just install-gate" not in proc.stdout
    assert not any(r.method == "POST" and r.path.endswith("/pulls") for r in state.requests)


def test_gate_sees_a_hook_that_is_moved_away(tmp_path: Path, monkeypatch, capsys) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=t", "-c",
                        "user.email=t@example.invalid", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    for folder in ("hooks", "docs"):
        (tmp_path / folder).mkdir()
    (tmp_path / "hooks/a.sh").write_text("echo one\necho two\necho three\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    git("mv", "hooks/a.sh", "docs/a.sh")
    git("commit", "-qm", "move")
    monkeypatch.chdir(tmp_path)
    assert _gitea_pr_module()._check_clean_machine_gate("HEAD~1", "HEAD")[0] is False
    assert "(hooks/a.sh)" in capsys.readouterr().out


def test_gate_refuses_stale_report_for_old_sha(tmp_path: Path) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"install.sh": "#!/bin/sh\n"})
    report_dir = clone / ".first-run-gate"
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "report.json").write_text(
        json.dumps({"state": "pass", "git_head": "0" * 40}), encoding="utf-8"
    )
    state = FakeGiteaState(compare_response={"total_commits": 1}, created_pr={"number": 42})
    with FakeGiteaServer(state) as srv:
        proc = run_cli(
            srv,
            "open",
            "--head",
            "feat/x",
            "--title",
            "T",
            "--body",
            "B",
            cwd=clone,
            expect_requests=False,
        )
    assert proc.returncode == 1
    assert "refusing:" in proc.stdout
    assert not any(r.method == "POST" and r.path.endswith("/pulls") for r in state.requests)


def test_gate_allows_passing_report_for_head(tmp_path: Path) -> None:
    clone, head_sha = _make_repo_with_branch(tmp_path, {"install.sh": "#!/bin/sh\n"})
    report_dir = clone / ".first-run-gate"
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "report.json").write_text(
        json.dumps({"state": "pass", "git_head": head_sha}), encoding="utf-8"
    )
    state = FakeGiteaState(compare_response={"total_commits": 1}, created_pr={"number": 42})
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "open", "--head", "feat/x", "--title", "T", "--body", "B", cwd=clone)
    assert proc.returncode == 0
    assert "42" in proc.stdout
    assert any(r.method == "POST" and r.path.endswith("/pulls") for r in state.requests)


def test_gate_wants_the_installer_test_where_the_repo_has_one(tmp_path: Path) -> None:
    clone, head_sha = _make_repo_with_branch(
        tmp_path, {"install.sh": "#!/bin/sh\n"}, base_files={"scripts/clean-install-gate.sh": "#!/bin/sh\n"})
    small, real = clone / ".first-run-gate/report.json", clone / "state/clean-install-gate.json"
    for report, code in ((small, 1), (real, 0)):
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"state": "pass", "git_head": head_sha}), encoding="utf-8")
        state = FakeGiteaState(compare_response={"total_commits": 1}, created_pr={"number": 42})
        with FakeGiteaServer(state) as srv:
            proc = run_cli(srv, "open", "--head", "feat/x", "--title", "T", "--body", "B", cwd=clone,
                           expect_requests=code == 0)
        assert proc.returncode == code, proc.stdout + proc.stderr
        assert ("bash scripts/clean-install-gate.sh" in proc.stdout) == (code == 1)


def test_gate_override_opens_and_appends_body_note(tmp_path: Path) -> None:
    clone, head_sha = _make_repo_with_branch(tmp_path, {"install.sh": "#!/bin/sh\n"})
    state = FakeGiteaState(compare_response={"total_commits": 1}, created_pr={"number": 42})
    with FakeGiteaServer(state) as srv:
        proc = run_cli(
            srv,
            "open",
            "--head",
            "feat/x",
            "--title",
            "T",
            "--body",
            "Original body",
            cwd=clone,
            extra_env={"GITEA_PR_GATE_OVERRIDE": "1"},
        )
    assert proc.returncode == 0
    posts = [r for r in state.requests if r.method == "POST" and r.path.endswith("/pulls")]
    assert len(posts) == 1
    expected_note = (
        f"\n\n> Opened with GITEA_PR_GATE_OVERRIDE=1: no clean-machine gate pass "
        f"for {head_sha[:7]} (changes install/hook/settings files)."
    )
    assert posts[0].body["body"] == f"Original body{expected_note}"


@pytest.mark.parametrize(
    "changed_file",
    [
        "hooks/discipline/x.sh",
        "features/foo/install.sh",
        ".claude/settings.json",
    ],
)
def test_gate_triggers_on_matching_patterns(tmp_path: Path, changed_file: str) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {changed_file: "x\n"})
    state = FakeGiteaState(compare_response={"total_commits": 1}, created_pr={"number": 42})
    with FakeGiteaServer(state) as srv:
        proc = run_cli(
            srv,
            "open",
            "--head",
            "feat/x",
            "--title",
            "T",
            "--body",
            "B",
            cwd=clone,
            expect_requests=False,
        )
    assert proc.returncode == 1
    assert changed_file in proc.stdout
    assert not any(r.method == "POST" and r.path.endswith("/pulls") for r in state.requests)


COMPLETE_RUNBOOK = """## Runbook
### Get inputs
Download the input file.
### Install
Copy the script into place.
### Configure
Set `INPUT_PATH`.
### Verify
Run it with the downloaded input.
### Undo
Remove the script.
"""


NEW_SCRIPT_RUNBOOK = COMPLETE_RUNBOOK.replace("Run it", "Run `scripts/new.sh`")


def _open_runbook_pr(
    clone: Path, *, body_args: tuple[str, str] = ("--body", "Original body"),
    extra_env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[RecordedRequest]]:
    state = FakeGiteaState()
    env = {"GITEA_PR_NO_RUNBOOK": "", "GITEA_PR_GATE_OVERRIDE": "", **(extra_env or {})}
    with FakeGiteaServer(state) as srv:
        proc = run_cli(
            srv, "open", "--head", "feat/x", "--title", "T", *body_args,
            cwd=clone, extra_env=env, expect_requests=False,
        )
    return proc, [request for request in state.requests if request.method == "POST"]


@pytest.fixture
def open_runbook(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    """Exercise the CLI and real git operations with an in-process Gitea API stub."""
    cli = runpy.run_path(str(SCRIPT_PATH))
    main = cli["main"]

    def open_pr(
        clone: Path, *, body_args: tuple[str, str] = ("--body", "Original body"),
        extra_env: dict[str, str] | None = None,
        head: str = "feat/x", open_pulls: list[dict] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], list[RecordedRequest]]:
        posts = []

        def api_request(base_url, token, method, path, *, payload=None):
            if method == "POST" and path.endswith("/pulls"):
                posts.append(RecordedRequest(method, path, f"token {token}", payload))
                return 201, {"number": 42}, {}
            if method == "GET" and "/compare/" in path and ":" not in head:
                return 200, {"total_commits": 1}, {}
            if method == "GET" and path.endswith("/pulls?state=open"):
                return 200, open_pulls or [], {}
            pytest.fail(f"Unexpected request: {method} {path}")

        argv = ["open", "--repo", "o/r", "--head", head, "--title", "T", *body_args]
        with monkeypatch.context() as patch:
            patch.chdir(clone)
            patch.setitem(main.__globals__, "api_request", api_request)
            env = {
                "GITEA_URL": "http://127.0.0.1", "GITEA_REPO": "o/r", "GITEA_TOKEN": SECRET_TOKEN,
                "GITEA_PR_NO_RUNBOOK": "", "GITEA_PR_GATE_OVERRIDE": "", **(extra_env or {}),
            }
            for key, value in env.items():
                patch.setenv(key, value)
            returncode = main(argv)
        output = capsys.readouterr()
        return subprocess.CompletedProcess(argv, returncode, output.out, output.err), posts

    return open_pr


@pytest.mark.parametrize(
    "path, content, kind",
    [
        ("justfile", "deploy:\n    @true\n", "recipe deploy"),
        ("scripts/new.sh", "#!/bin/sh\n", "executable entry point"),
        ("bin/new.py", 'if __name__ == "__main__":\n    pass\n', "executable entry point"),
        ("hooks/nested/new.sh", "true\n", "hook entry point"),
        ("scheduler.conf", "job = '0 3 * * *'\n", "schedule"),
        ("scheduler.conf", "job = '*/15 * * * *'\n", "schedule"),
        ("scheduler.conf", "command = crontab\n", "schedule"),
        ("scheduler.conf", "command = tool --install-cron\n", "schedule"),
        ("job.service", "[Service]\n", "schedule"),
        ("job.timer", "[Timer]\n", "schedule"),
        ("features/foo/install.sh", "true\n", "feature installer"),
    ],
)
def test_runbook_gate_refuses_triggers_without_runbook(
    tmp_path: Path, path: str, content: str, kind: str,
) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {path: content})
    proc, posts = _open_runbook_pr(clone, extra_env={"GITEA_PR_GATE_OVERRIDE": "1"})
    assert proc.returncode == 1
    assert f"{path} ({kind})" in proc.stdout
    assert "missing Get inputs" in proc.stdout
    assert "README.md or docs/" in proc.stdout
    assert not posts


def test_runbook_gate_accepts_touched_readme(tmp_path: Path) -> None:
    clone, _ = _make_repo_with_branch(
        tmp_path, {"scripts/new.sh": "#!/bin/sh\n", "README.md": NEW_SCRIPT_RUNBOOK},
    )
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [post.body["body"] for post in posts] == ["Original body"]


def test_runbook_gate_accepts_existing_doc_that_names_entry_point(tmp_path: Path) -> None:
    clone, _ = _make_repo_with_branch(
        tmp_path, {"scripts/new.sh": "#!/bin/sh\n"},
        base_files={"docs/x.md": NEW_SCRIPT_RUNBOOK},
    )
    proc, posts = _open_runbook_pr(clone / "scripts")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


def test_runbook_gate_reports_missing_and_empty_steps(tmp_path: Path) -> None:
    runbook = NEW_SCRIPT_RUNBOOK.split("### Undo")[0].replace("Copy the script into place.", "")
    clone, _ = _make_repo_with_branch(
        tmp_path, {"scripts/new.sh": "#!/bin/sh\n", "README.md": runbook},
    )
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 1
    assert "missing Undo" in proc.stdout
    assert "empty Install" in proc.stdout
    assert not posts


@pytest.mark.parametrize(
    "configure, allowed",
    [("Use the defaults.", False), ("No settings", False),
     ("No settings: it takes no options", True)],
)
def test_runbook_gate_checks_configure(tmp_path: Path, configure: str, allowed: bool) -> None:
    runbook = NEW_SCRIPT_RUNBOOK.replace("### Configure\nSet `INPUT_PATH`.", f"**Configure:** {configure}")
    clone, _ = _make_repo_with_branch(
        tmp_path, {"scripts/new.sh": "#!/bin/sh\n", "README.md": runbook},
    )
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == (0 if allowed else 1)
    assert len(posts) == int(allowed)
    if not allowed:
        assert "Configure needs" in proc.stdout


@pytest.mark.parametrize("use_body_file", [False, True])
def test_runbook_gate_refuses_body_only_runbook(tmp_path: Path, use_body_file: bool) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"scripts/new.sh": "#!/bin/sh\n"})
    body_args = ("--body", COMPLETE_RUNBOOK)
    if use_body_file:
        body_file = tmp_path / "body.md"
        body_file.write_text(COMPLETE_RUNBOOK, encoding="utf-8")
        body_args = ("--body-file", str(body_file))
    proc, posts = _open_runbook_pr(clone, body_args=body_args)
    assert proc.returncode == 1
    assert "must live in a repo doc" in proc.stdout
    assert "PR body leaves the repo on merge" in proc.stdout
    assert not posts


def test_runbook_gate_override_appends_note(tmp_path: Path) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"scripts/new.sh": "#!/bin/sh\n"})
    proc, posts = _open_runbook_pr(clone, extra_env={"GITEA_PR_NO_RUNBOOK": "report only"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [post.body["body"] for post in posts] == [
        "Original body\n\n> Runbook gate overridden: report only",
    ]


def test_runbook_gate_allows_edit_to_existing_script(tmp_path: Path) -> None:
    clone, _ = _make_repo_with_branch(
        tmp_path, {"scripts/old.sh": "#!/bin/sh\necho updated\n"},
        base_files={"scripts/old.sh": "#!/bin/sh\n"},
    )
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [post.body["body"] for post in posts] == ["Original body"]


@pytest.mark.parametrize("line, command", [
    ("0 3 * * * python3 scripts/nightly.py", "scripts/nightly.py"),
    ("@daily just nightly", "just nightly"),
])
def test_runbook_schedule_requires_command_in_section(tmp_path: Path, line: str, command: str) -> None:
    clone, _ = _make_repo_with_branch(
        tmp_path, {"jobs": line + "\n"},
        base_files={"README.md": f"Overview of `{command}`.\n\n{COMPLETE_RUNBOOK}"},
    )
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 1 and "jobs (schedule)" in proc.stdout
    assert not posts

    documented = tmp_path / "documented"
    documented.mkdir()
    clone, _ = _make_repo_with_branch(
        documented, {"jobs": line + "\n"},
        base_files={"README.md": COMPLETE_RUNBOOK.replace("Run it", f"Run `{command}`")},
    )
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 0 and len(posts) == 1


@pytest.mark.parametrize("line, command", [
    ("new-tool", "new-tool"),
    ("new-tool --daily", "new-tool"),
    ("$(get-tool)", "$(get-tool)"),
])
def test_runbook_detects_bare_cron_command(tmp_path: Path, line: str, command: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"deploy/jobs": f"0 3 * * * {line}\n"})
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "deploy/jobs (schedule)" in proc.stdout
    assert not posts

    (clone / "README.md").write_text(COMPLETE_RUNBOOK)
    _git(clone, "add", "README.md")
    _git(clone, "commit", "-m", "Add unrelated runbook")
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "deploy/jobs (schedule)" in proc.stdout
    assert not posts

    (clone / "README.md").write_text(COMPLETE_RUNBOOK.replace("Run it", f"Run `{command}`"))
    _git(clone, "commit", "-am", "Document scheduled command")
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


@pytest.mark.parametrize("doc", ["README.md", "docs/deploy.md"])
def test_runbook_rejects_unrelated_touched_runbook(tmp_path: Path, doc: str, open_runbook) -> None:
    overview = "Overview of `scripts/new.sh`.\n\n"
    clone, _ = _make_repo_with_branch(
        tmp_path, {"scripts/new.sh": "#!/bin/sh\n", doc: overview + COMPLETE_RUNBOOK},
        base_files={doc: COMPLETE_RUNBOOK},
    )
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "scripts/new.sh (executable entry point)" in proc.stdout
    assert not posts

    (clone / doc).write_text(overview + NEW_SCRIPT_RUNBOOK)
    _git(clone, "commit", "-am", "Name the entry point in the runbook")
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


@pytest.mark.parametrize("path, old, new, kind, command", [
    ("job.service", "[Service]\n", "[Service]\nExecStart=/usr/bin/nightly --daily\n",
     "schedule", "/usr/bin/nightly"),
    ("job.timer", "[Timer]\n", "[Timer]\nOnCalendar=daily\n", "schedule", "job.timer"),
    ("scripts/old.py", "pass\n", 'if __name__ == "__main__":\n    pass\n',
     "executable entry point", "scripts/old.py"),
    ("features/tools/old.sh", "true\n", "#!/bin/sh\ntrue\n",
     "executable entry point", "features/tools/old.sh"),
])
def test_runbook_detects_new_entry_in_existing_file(
    tmp_path: Path, path: str, old: str, new: str, kind: str, command: str, open_runbook,
) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {path: new}, base_files={path: old})
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and f"{path} ({kind})" in proc.stdout
    assert not posts

    (clone / "README.md").write_text(COMPLETE_RUNBOOK.replace("Run it", f"Run `{command}`"))
    _git(clone, "add", "README.md")
    _git(clone, "commit", "-m", "Document new entry point")
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


@pytest.mark.parametrize("path, section, directive, original, changed", [
    ("job.service", "Service", "ExecStart", "/x", "/y"),
    ("job.timer", "Timer", "OnCalendar", "daily", "weekly"),
    ("job.service.d/override.conf", "Service", "ExecStart", "/x", "/y"),
    ("job.timer.d/override.conf", "Timer", "OnCalendar", "daily", "weekly"),
])
def test_runbook_requires_new_systemd_value(
    tmp_path: Path, path: str, section: str, directive: str, original: str, changed: str,
    open_runbook,
) -> None:
    clone, _ = _make_repo_with_branch(
        tmp_path, {path: f"[{section}]\n{directive} = {original}  \n"},
        base_files={path: f"[{section}]\n{directive}={original}\n"},
    )
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1

    (clone / path).write_text(f"[{section}]\n{directive} = {changed}\n")
    _git(clone, "commit", "-am", "Change the directive value")
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and f"{path} (schedule)" in proc.stdout
    assert not posts


@pytest.mark.parametrize("path, content, reference", [
    ("job.service.d/override.conf", "[Service]\nExecStart=/usr/bin/nightly\n", "/usr/bin/nightly"),
    ("job.timer.d/override.conf", "[Timer]\nOnCalendar=daily\n", "job.timer"),
])
def test_runbook_requires_documentation_for_new_systemd_drop_in(
    tmp_path: Path, path: str, content: str, reference: str, open_runbook,
) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {path: content})
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and f"{path} (schedule)" in proc.stdout
    assert not posts

    (clone / "README.md").write_text(COMPLETE_RUNBOOK.replace("Run it", f"Check `{reference}`"))
    _git(clone, "add", "README.md")
    _git(clone, "commit", "-m", "Document the systemd drop-in")
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


def test_runbook_ignores_edit_to_existing_main_guard(tmp_path: Path, open_runbook) -> None:
    guard = 'if __name__ == "__main__":\n'
    clone, _ = _make_repo_with_branch(
        tmp_path, {"bin/old.py": guard + "    print('updated')\n"},
        base_files={"bin/old.py": guard + "    pass\n"},
    )
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


def test_runbook_uses_requested_head_and_fetches_base(tmp_path: Path) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"scripts/new.sh": "#!/bin/sh\n"})
    _git(clone, "checkout", "main")
    _git(clone, "commit", "--allow-empty", "-m", "Advance origin main")
    _git(clone, "push", "origin", "main")
    _git(clone, "update-ref", "refs/remotes/origin/main", "main^")
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 1 and "scripts/new.sh" in proc.stdout
    assert not posts
    _git(clone, "merge-base", "--is-ancestor", "main", "origin/main")


def test_open_fetches_and_gates_remote_only_head(tmp_path: Path, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"scripts/new.sh": "#!/bin/sh\n"})
    _git(clone, "push", "origin", "feat/x")
    _git(clone, "checkout", "main")
    _git(clone, "branch", "-D", "feat/x")
    _git(clone, "update-ref", "-d", "refs/remotes/origin/feat/x")
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "scripts/new.sh (executable entry point)" in proc.stdout
    assert not posts
    _git(clone, "rev-parse", "--verify", "refs/remotes/origin/feat/x")


@pytest.mark.parametrize("base_state", ["cached", "missing", "override"])
def test_open_handles_base_fetch_failure(tmp_path: Path, base_state: str, open_runbook) -> None:
    files = (
        {"scripts/new.sh": "#!/bin/sh\n"} if base_state == "override"
        else {"docs/example.md": "Example\n"}
    )
    clone, _ = _make_repo_with_branch(tmp_path, files)
    _git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    if base_state != "cached":
        _git(clone, "update-ref", "-d", "refs/remotes/origin/main")
    env = {"GITEA_PR_NO_RUNBOOK": "origin offline"} if base_state == "override" else {}
    proc, posts = open_runbook(clone, extra_env=env)
    output = proc.stdout + proc.stderr
    assert "could not fetch origin main" in output
    assert proc.returncode == int(base_state == "missing"), output
    assert len(posts) == int(base_state != "missing")
    if base_state == "cached":
        assert "warning:" in output and "refs/remotes/origin/main" in output
    elif base_state == "missing":
        assert "refusing:" in output and "runbook gate" not in output
    else:
        assert "Runbook gate overridden: origin offline" in posts[0].body["body"]


@pytest.mark.parametrize("destination", ["scripts/new.sh", "features/x/install.sh"])
def test_runbook_triggers_on_renamed_or_copied_entry_point(tmp_path: Path, destination: str) -> None:
    clone = _init_git_repo_with_origin(tmp_path, {"old.sh": "#!/bin/sh\n"})
    _git(clone, "checkout", "-b", "feat/x")
    (clone / destination).parent.mkdir(parents=True)
    _git(clone, "mv", "old.sh", destination)
    _git(clone, "commit", "-m", "Move entry point")
    proc, posts = _open_runbook_pr(clone, extra_env={"GITEA_PR_GATE_OVERRIDE": "1"})
    assert proc.returncode == 1 and f"triggered by {destination}" in proc.stdout
    assert not posts

    # Editing the copy source makes Git report C100 for the destination.
    _git(clone, "checkout", "-b", "copy", "main")
    source = clone / "old.sh"
    (clone / destination).parent.mkdir(parents=True, exist_ok=True)
    (clone / destination).write_bytes(source.read_bytes())
    source.write_text("#!/bin/sh\necho changed\n", encoding="utf-8")
    _git(clone, "add", "old.sh", destination)
    _git(clone, "commit", "-m", "Copy entry point")
    _git(clone, "branch", "-f", "feat/x", "copy")
    proc, posts = _open_runbook_pr(clone, extra_env={"GITEA_PR_GATE_OVERRIDE": "1"})
    assert proc.returncode == 1 and f"triggered by {destination}" in proc.stdout
    assert not posts


@pytest.mark.parametrize("declaration, kind", [
    ('deploy env="prod":\n    @true\n', "recipe deploy"),
    ("mod deploy\n", "module deploy"),
])
def test_runbook_detects_default_parameter_and_module(tmp_path: Path, declaration: str, kind: str) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"justfile": declaration})
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 1 and kind in proc.stdout
    assert not posts


def test_runbook_ignores_existing_recipe_header_edit(tmp_path: Path) -> None:
    clone, _ = _make_repo_with_branch(
        tmp_path, {"justfile": "deploy env:\n    @true\n"},
        base_files={"justfile": "deploy:\n    @true\n"},
    )
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 0 and len(posts) == 1


@pytest.mark.parametrize("line, is_schedule", [
    ("1 2 3 4 5", False),
    ("1 2 3 4 5 6", False),
    ("0 3 * * * ", False),
    ("The values 1 2 3 4 5 are sample inputs.", False),
    ("# uncle-j-nightly", False),
    ("@daily bash scripts/nightly.sh", True),
    ("@hourly cd /opt/project && just update", True),
    ("@reboot /opt/project/scripts/start.sh", True),
    ("@weekly python3 scripts/cleanup.py", True),
])
def test_runbook_distinguishes_cron_from_numeric_text(
    tmp_path: Path, line: str, is_schedule: bool, open_runbook,
) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"jobs": line + "\n"})
    proc, posts = open_runbook(clone)
    assert proc.returncode == int(is_schedule)
    assert ("jobs (schedule)" in proc.stdout) == is_schedule
    assert len(posts) == int(not is_schedule)


@pytest.mark.parametrize("paths", [
    ("CHANGELOG.md", "changelog.d/x.md", "notes.txt"),
    ("ChangeLog.local",),
    ("HaNdOfF",),
    ("notes/handoff.d/x.conf",),
])
def test_runbook_skips_cron_lines_in_release_notes_and_text_files(
    tmp_path: Path, paths: tuple[str, ...], open_runbook,
) -> None:
    line = "1 2 3 4 5 jobs completed\n"
    clone, _ = _make_repo_with_branch(tmp_path, dict.fromkeys(paths, line))
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1

    (clone / "jobs").write_text(line)
    _git(clone, "add", "jobs")
    _git(clone, "commit", "-m", "Add standalone job")
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "jobs (schedule)" in proc.stdout
    assert not posts


@pytest.mark.parametrize("content, executable", [
    ("if __name__ == '__main__':\n    pass\n", True),
    ('# if __name__ == "__main__":\n', False),
    ('note = """\nif __name__ == "__main__":\n"""\n', False),
])
def test_runbook_recognizes_real_python_main_guard(tmp_path: Path, content: str, executable: bool) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"bin/new.py": content})
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == int(executable)
    assert len(posts) == int(not executable)


@pytest.mark.parametrize("files, reference", [
    ({"scripts/new.sh": "#!/bin/sh\n"}, "other/new.sh"),
    ({"justfile": "clean:\n    @true\n"}, "clean"),
])
def test_runbook_requires_full_entry_point_or_just_invocation(
    tmp_path: Path, files: dict[str, str], reference: str,
) -> None:
    clone, _ = _make_repo_with_branch(
        tmp_path, files, base_files={"README.md": COMPLETE_RUNBOOK.replace("Run it", f"Run `{reference}`")},
    )
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 1 and "runbook gate triggered" in proc.stdout
    assert not posts


@pytest.mark.parametrize("heading", ["### Notes", "#### Example", "Notes\n-----", "####"])
def test_runbook_heading_ends_previous_step(tmp_path: Path, heading: str) -> None:
    runbook = COMPLETE_RUNBOOK.replace("## Runbook\n", "## Runbook\nRun `scripts/new.sh`.\n")
    clone, _ = _make_repo_with_branch(tmp_path, {
        "scripts/new.sh": "#!/bin/sh\n",
        "README.md": runbook.replace("Copy the script", f"{heading}\nCopy the script"),
    })
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 1 and "empty Install" in proc.stdout
    assert not posts


@pytest.mark.parametrize("original, replacement, problem", [
    *[("Copy the script into place.", value, "empty Install")
      for value in ("TBD", "-", "TODO", "n/a", "<!-- TODO -->", "...")],
    ("Set `INPUT_PATH`.", "No settings to configure.", "Configure needs"),
    *[("Set `INPUT_PATH`.", f"Set `{knob}`.", "")
      for knob in ("TIMEOUT=60", "--timeout=60", "-c", "config/foo.toml", "$FOO_DIR")],
])
def test_runbook_requires_substantive_steps_and_accepts_real_knobs(
    tmp_path: Path, original: str, replacement: str, problem: str,
) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {
        "scripts/new.sh": "#!/bin/sh\n",
        "README.md": NEW_SCRIPT_RUNBOOK.replace(original, replacement),
    })
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == int(bool(problem))
    assert problem in proc.stdout
    assert len(posts) == int(not problem)


def test_runbook_inline_backticks_do_not_open_fence(tmp_path: Path) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {
        "scripts/new.sh": "#!/bin/sh\n",
        "README.md": NEW_SCRIPT_RUNBOOK.replace("Copy the script into place.", "```copy```"),
    })
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 0 and len(posts) == 1


@pytest.mark.parametrize("command", [
    "cd /opt/proj/Uncle-J-s-Refinery",
    "echo .uncle-j-memory",
    "echo UNCLE-J-AGY-START",
    "crontab -l > updated",
])
def test_runbook_ignores_existing_script_schedule_mentions(tmp_path: Path, command: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(
        tmp_path, {"scripts/old.sh": f"#!/bin/sh\n{command}\n"},
        base_files={"scripts/old.sh": "#!/bin/sh\ncrontab -l > old\n"},
    )
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


# q73: the gate fired on any added line with the word "crontab" (#600: a `crontab*)`
# case pattern in a guard). Only a crontab command invocation counts as a schedule.
@pytest.mark.parametrize("content", [
    'case "$b" in\n  crontab*) return 0 ;;\nesac\n',
    "Never edit the crontab by hand; see the crontab section.\n",
    "PROTECTED = ('crontab.bak', 'crontab*')\n",
    "listing = crontab(\"-l\")\n",
    "current=$(crontab -l 2>/dev/null || true)\n",
    "bin=\"$(command -v crontab 2>/dev/null || true)\"\n",
])
def test_runbook_ignores_crontab_word_without_command(tmp_path: Path, content: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"lib/guard.txt.in": content})
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


@pytest.mark.parametrize("content", [
    "crontab -l | { cat; echo \"$line\"; } | crontab -\n",
    "printf '%s\\n' \"$x\" | crontab -\n",
    "sudo crontab -u bill /tmp/new\n",
    "subprocess.run([\"crontab\", tmp], check=True)\n",
    "Run `crontab -e` and add the line.\n",
    "install: crontab ops/jobs.cron\n",
    "write = crontab(\"-\", expected)\n",
    # manager review r1: wrappers and a path still name the crontab command
    "/usr/bin/crontab /tmp/t\n",
    "env crontab -\n",
    "command crontab -\n",
    "nohup crontab f\n",
    "printf x | xargs crontab\n",
    "sudo -u bill nice -n 5 /usr/bin/crontab -\n",
    "timeout 5s env -i A=b crontab -\n",
])
def test_runbook_still_flags_crontab_commands(tmp_path: Path, content: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"lib/guard.txt.in": content})
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "lib/guard.txt.in (schedule)" in proc.stdout, proc.stdout
    assert not posts


# q89: argv-list `crontab -l` only reads (q85's retire_check.py tripped the schedule trigger).
@pytest.mark.parametrize("content", [
    'subprocess.run(["crontab", "-l"], capture_output=True, text=True)\n',
    "subprocess.run(['crontab', '-l'])\n",
])
def test_runbook_ignores_argv_crontab_list(tmp_path: Path, content: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"lib/guard.txt.in": content})
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


PRINTF_CRON_SCRIPT = (
    "#!/usr/bin/env bash\n"
    "cron_line() {\n"
    "  printf '23 4 * * * cd %q && timeout 300 bash scripts/job.sh >> state/job.log 2>&1 %s\\n' \\\n"
    "    \"$ROOT\" \"$MARKER\"\n"
    "}\n"
)


def _gitea_pr_module():
    import importlib.util
    import sys
    sys.path.insert(0, str(SCRIPT_PATH.parent))
    spec = importlib.util.spec_from_file_location("gitea_pr_q89", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_printf_cron_template_command_has_no_format_residue(tmp_path: Path) -> None:
    gitea_pr = _gitea_pr_module()
    command = "cd %q && timeout 300 bash scripts/job.sh >> state/job.log 2>&1 %s\\n' \\"
    assert gitea_pr.PRINTF_RESIDUE.sub("", command) == \
        "cd %q && timeout 300 bash scripts/job.sh >> state/job.log 2>&1"
    # an ordinary cron command keeps its closing quote
    assert gitea_pr.PRINTF_RESIDUE.sub("", "tool 'arg'") == "tool 'arg'"


def test_printf_cron_template_runbook_can_name_it(tmp_path: Path) -> None:
    # q87 part 2 (#733): the schedule command came out as "… 2>&1 %s\n' \", which no runbook can name.
    runbook = COMPLETE_RUNBOOK.replace(
        "Run it", "Run `scripts/job.sh`; cron runs `timeout 300 bash scripts/job.sh >> state/job.log 2>&1`")
    clone, _ = _make_repo_with_branch(
        tmp_path, {"scripts/job.sh": PRINTF_CRON_SCRIPT, "docs/RUNBOOKS.md": runbook})
    proc, posts = _open_runbook_pr(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


def test_real_runbook_sections_pass_without_override() -> None:
    # q85 "Project retirement" and q87 "Public mirror push" sections need their `### Runbook` heading.
    gitea_pr = _gitea_pr_module()
    text = (SCRIPT_PATH.parent.parent / "docs/RUNBOOKS.md").read_text()
    found = {}
    for section_text, section in gitea_pr._runbook_sections(text):
        for name in ("scripts/retire_check.py",):
            if name in section_text and gitea_pr._names_commands(section_text, {name}):
                found[name] = gitea_pr._runbook_problems(section)
    assert found == {"scripts/retire_check.py": []}


def test_runbook_recognizes_only_trailing_case_sensitive_cron_label(tmp_path: Path, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"jobs": "entry '0 3 * * * tool # uncle-j-foo'\n"})
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "jobs (schedule)" in proc.stdout
    assert not posts

    (clone / "jobs").write_text("entry '0 3 * * * tool # UNCLE-J-FOO'\n"
                               "entry '0 3 * * * tool # uncle-j-foo disabled'\n")
    _git(clone, "commit", "-am", "Replace cron label with non-matching text")
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


def test_runbook_preserves_html_comment_opener_in_fenced_code(tmp_path: Path, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {
        "scripts/new.sh": "#!/bin/sh\n",
        "README.md": NEW_SCRIPT_RUNBOOK.replace(
            "Copy the script into place.",
            "<!--\n## Hidden heading\n-->\n~~~html\n<!--\n~~~\nCopy the script.",
        ),
    })
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


def test_runbook_keeps_list_item_before_thematic_break(tmp_path: Path, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {
        "scripts/new.sh": "#!/bin/sh\n",
        "README.md": NEW_SCRIPT_RUNBOOK.replace("Copy the script into place.", "- Copy the script.\n---"),
    })
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


@pytest.mark.parametrize("wrapper", [
    "flock -n /tmp/nightly.lock", "env MODE=prod", "MODE=prod", "timeout 30",
    "nice -n 10", "uv run", "ionice -c 3",
])
def test_runbook_detects_wrapped_cron_commands(tmp_path: Path, wrapper: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"jobs": f"0 3 * * * {wrapper} python3 scripts/nightly.py\n"})
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "jobs (schedule)" in proc.stdout
    assert not posts


@pytest.mark.parametrize("wrapper", ["nohup", "sudo", "stdbuf -oL", "setsid", "chronic"])
def test_runbook_detects_direct_script_under_cron_wrapper(tmp_path: Path, wrapper: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"jobs": f"0 3 * * * {wrapper} ./scripts/nightly.py\n"})
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "jobs (schedule)" in proc.stdout
    assert not posts


@pytest.mark.parametrize("command", ["$HOME/bin/new-tool", "${HOME}/bin/new-tool", "~/bin/new-tool",
                                     "new-tool", 'new-tool --mode "daily"', "$(get-tool)"])
def test_runbook_requires_each_cron_command(tmp_path: Path, command: str, open_runbook) -> None:
    for documented in (False, True):
        repo = tmp_path / str(documented)
        repo.mkdir()
        reference = f" and `{command}`" if documented else ""
        clone, _ = _make_repo_with_branch(
            repo, {"jobs": f"0 3 * * * ./scripts/old.sh && {command}\n"},
            base_files={"README.md": COMPLETE_RUNBOOK.replace("Run it", f"Run `scripts/old.sh`{reference}")},
        )
        proc, posts = open_runbook(clone)
        if documented:
            assert proc.returncode == 0, proc.stdout + proc.stderr
            assert len(posts) == 1
        else:
            assert proc.returncode == 1 and "jobs (schedule)" in proc.stdout
            assert not posts


# Review round 3 (2026-12-06): a wrapped cron line whose command is documented was refused, a base that
# could not be fetched or found skipped the clean-machine gate, and `<!--` in a code span blanked a runbook.
@pytest.mark.parametrize("command, reference", [
    ("flock -n /tmp/nightly.lock python3 scripts/nightly.py", "scripts/nightly.py"),
    ("env MODE=prod python3 scripts/nightly.py", "scripts/nightly.py"),
    ("MODE=prod python3 scripts/nightly.py", "scripts/nightly.py"),
    ("timeout -s KILL 30 python3 scripts/nightly.py", "scripts/nightly.py"),
    ("nice -n 10 ionice -c 3 python3 scripts/nightly.py", "scripts/nightly.py"),
    ("uv run --with x python3 scripts/nightly.py", "scripts/nightly.py"),
    ("/usr/bin/flock /tmp/nightly.lock -c 'python3 scripts/nightly.py'", "scripts/nightly.py"),
    ("cd /opt/project && nohup timeout 30 scripts/nightly.py >> /tmp/log 2>&1", "scripts/nightly.py"),
    ("cd /opt/project && just update >> /tmp/log 2>&1", "just update"),
])
def test_runbook_accepts_documented_wrapped_cron_command(
    tmp_path: Path, command: str, reference: str, open_runbook,
) -> None:
    clone, _ = _make_repo_with_branch(
        tmp_path, {"jobs": f"0 3 * * * {command}\n"},
        base_files={"README.md": COMPLETE_RUNBOOK.replace("Run it", f"Run `{reference}`")},
    )
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


def test_runbook_override_without_any_base_still_needs_clean_machine_gate(tmp_path: Path, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {"scripts/new.sh": "#!/bin/sh\n"})
    _git(clone, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    _git(clone, "update-ref", "-d", "refs/remotes/origin/main")
    _git(clone, "branch", "-D", "main")
    proc, posts = open_runbook(clone, extra_env={"GITEA_PR_NO_RUNBOOK": "origin offline"})
    assert proc.returncode == 1 and "clean-machine gate" in proc.stdout, proc.stdout + proc.stderr
    assert not posts

    proc, posts = open_runbook(clone, extra_env={
        "GITEA_PR_NO_RUNBOOK": "origin offline", "GITEA_PR_GATE_OVERRIDE": "1",
    })
    assert proc.returncode == 0, proc.stdout + proc.stderr
    body = posts[0].body["body"]
    assert "GITEA_PR_GATE_OVERRIDE=1" in body and "Runbook gate overridden: origin offline" in body


@pytest.mark.parametrize("install", [
    "Copy the script; `<!--` opens an HTML comment.",
    "Copy the script; ``a `<!--` b`` is text.",
])
def test_runbook_inline_code_comment_opener_is_text(tmp_path: Path, install: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {
        "scripts/new.sh": "#!/bin/sh\n",
        "README.md": NEW_SCRIPT_RUNBOOK.replace("Copy the script into place.", install),
    })
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


@pytest.mark.parametrize("install", [
    "Copy `the\n<!-- still code --> script` into place.",
    "Copy `the\n<!-- still code script` into place.",
])
def test_runbook_multiline_code_comment_opener_is_text(tmp_path: Path, install: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {
        "scripts/new.sh": "#!/bin/sh\n",
        "README.md": NEW_SCRIPT_RUNBOOK.replace("Copy the script into place.", install),
    })
    proc, posts = open_runbook(clone)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(posts) == 1


@pytest.mark.parametrize("install", [
    "`` <!-- TODO -->",
    "`\n`\n<!-- TODO: add instructions -->",
    "`\n\n<!-- TODO: add instructions ` -->",
])
def test_runbook_comment_after_code_span_still_hides_text(tmp_path: Path, install: str, open_runbook) -> None:
    clone, _ = _make_repo_with_branch(tmp_path, {
        "scripts/new.sh": "#!/bin/sh\n",
        "README.md": NEW_SCRIPT_RUNBOOK.replace("Copy the script into place.", install),
    })
    proc, posts = open_runbook(clone)
    assert proc.returncode == 1 and "empty Install" in proc.stdout
    assert not posts


def test_runbook_accepts_both_just_module_recipe_invocations(tmp_path: Path, open_runbook) -> None:
    for index, invocation in enumerate(("just deploy::nightly", "just deploy nightly")):
        repo = tmp_path / str(index)
        repo.mkdir()
        clone, _ = _make_repo_with_branch(
            repo, {"justfile": "mod deploy\n", "deploy.just": "nightly:\n    @true\n"},
            base_files={"README.md": COMPLETE_RUNBOOK.replace("Run it", f"Run `{invocation}`")},
        )
        proc, posts = open_runbook(clone)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert len(posts) == 1


# ── q40/q49 (2026-12-06): a read that gets no answer while waiting is transient ─────────────────────────────────────
# merge-when-ready died on one TimeoutError reading PR #569 although the PR was fine. Waits now retry reads with no
# answer until the deadline and count them; a merge POST with no answer is re-read, never retried blind.
TIMEOUT_ENV = {"GITEA_TIMEOUT": "0.5", "GITEA_REREAD_PAUSE": "0"}


def test_merge_when_ready_retries_a_read_timeout_while_waiting() -> None:
    state = FakeGiteaState(
        pr_responses=[{"number": 14, "state": "open", "mergeable": True, "head": {"sha": "sha14"}}],
        status_responses=[{"state": "success"}],
        pr_delays=[2.0],  # the first PR read times out
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "14", "--interval", "0", "--deadline", "60", extra_env=TIMEOUT_ENV)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "transient: request failed on /api/v1/repos/o/r/pulls/14" in proc.stdout
    assert "1 transient read error(s) retried while waiting" in proc.stdout
    assert len([r for r in state.requests if r.method == "POST" and r.path.endswith("/merge")]) == 1


def test_wait_ci_retries_a_status_read_timeout() -> None:
    state = FakeGiteaState(status_responses=[{"state": "success"}], status_delays=[2.0])
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "wait-ci", "sha1", "--interval", "0", "--deadline", "60", extra_env=TIMEOUT_ENV)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "success" in proc.stdout
    assert "1 transient read error(s) retried while waiting" in proc.stdout


def test_wait_ci_still_stops_at_the_deadline_when_reads_never_answer() -> None:
    state = FakeGiteaState(status_responses=[{"state": "success"}], status_delays=[2.0] * 20)
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "wait-ci", "sha1", "--interval", "0", "--deadline", "1.2", extra_env=TIMEOUT_ENV)
    assert proc.returncode == 1
    assert "DEADLINE" in proc.stdout
    assert "transient read error(s) retried" in proc.stdout


def test_merge_post_without_reply_is_re_read_and_counts_as_merged_when_it_landed() -> None:
    state = FakeGiteaState(
        pr_responses=[
            {"number": 15, "state": "open", "mergeable": True, "merged": False, "head": {"sha": "s15"}},
            {"number": 15, "state": "closed", "mergeable": False, "merged": True, "head": {"sha": "s15"}},
        ],
        status_responses=[{"state": "success"}],
        merge_delay=2.0,  # the merge goes through server-side but the reply never arrives in time
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "15", "--interval", "0", extra_env=TIMEOUT_ENV)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "confirmed by re-read" in proc.stdout
    assert len([r for r in state.requests if r.method == "POST" and r.path.endswith("/merge")]) == 1


def test_merge_post_without_reply_fails_when_the_re_read_shows_it_did_not_merge() -> None:
    state = FakeGiteaState(
        pr_responses=[{"number": 16, "state": "open", "mergeable": True, "merged": False, "head": {"sha": "s16"}}],
        status_responses=[{"state": "success"}],
        merge_delay=2.0,
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "16", extra_env=TIMEOUT_ENV)
    assert proc.returncode == 1
    assert "not merged after the merge request got no answer" in proc.stdout
    assert len([r for r in state.requests if r.method == "POST" and r.path.endswith("/merge")]) == 1


@pytest.fixture
def rotating_credentials(tmp_path: Path) -> dict[str, str]:
    token_file = tmp_path / "tokens"
    token_file.write_text(f"{OLD_TOKEN}\n{NEW_TOKEN}\n{THIRD_TOKEN}\n", encoding="utf-8")
    helper = tmp_path / "credential-helper"
    helper.write_text(
        '#!/bin/sh\n'
        'read -r token < "$GITEA_TEST_TOKENS"\n'
        'sed -i "1d" "$GITEA_TEST_TOKENS"\n'
        'printf "username=test\\npassword=%s\\n" "$token"\n',
        encoding="utf-8",
    )
    helper.chmod(0o700)
    return {
        "GITEA_TOKEN": "",
        "GITEA_TEST_TOKENS": str(token_file),
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "credential.helper",
        "GIT_CONFIG_VALUE_0": "",
        "GIT_CONFIG_KEY_1": "credential.helper",
        "GIT_CONFIG_VALUE_1": f'!"{helper}"',
        "GIT_TERMINAL_PROMPT": "0",
        "GITEA_BUSY_PAUSE": "0",
    }


def test_merge_when_ready_refreshes_token_after_pr_401(rotating_credentials: dict[str, str]) -> None:
    state = FakeGiteaState(
        get_auth_errors={(PR_PATH, f"token {OLD_TOKEN}"): 401},
        status_responses=[{"state": "success"}],
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "1", "--interval", "0", extra_env=rotating_credentials)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "1 token refresh(es) after HTTP 401" in proc.stdout
    assert "merged PR #1" in proc.stdout
    assert [(r.method, r.path, r.auth) for r in state.requests] == [
        ("GET", PR_PATH, f"token {OLD_TOKEN}"),
        ("GET", PR_PATH, f"token {NEW_TOKEN}"),
        ("GET", STATUS_PATH, f"token {NEW_TOKEN}"),
        ("POST", MERGE_PATH, f"token {NEW_TOKEN}"),
    ]


def test_wait_ci_refreshes_token_after_status_401(rotating_credentials: dict[str, str]) -> None:
    state = FakeGiteaState(
        get_auth_errors={(STATUS_PATH, f"token {OLD_TOKEN}"): 401},
        status_responses=[{"state": "success"}],
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "wait-ci", "abc123", "--interval", "0", extra_env=rotating_credentials)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "1 token refresh(es) after HTTP 401" in proc.stdout
    assert "success" in proc.stdout.splitlines()
    assert [(r.method, r.path, r.auth) for r in state.requests] == [
        ("GET", STATUS_PATH, f"token {OLD_TOKEN}"),
        ("GET", STATUS_PATH, f"token {NEW_TOKEN}"),
    ]


def test_merge_when_ready_stops_after_two_pr_401s(rotating_credentials: dict[str, str]) -> None:
    state = FakeGiteaState(get_auth_errors={
        (PR_PATH, f"token {OLD_TOKEN}"): 401,
        (PR_PATH, f"token {NEW_TOKEN}"): 401,
    })
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "1", "--interval", "0", extra_env=rotating_credentials)
    assert proc.returncode == 1
    assert f"STOP: Gitea refused the token twice (HTTP 401) on {PR_PATH}" in proc.stderr
    assert "1 token refresh(es) after HTTP 401" in proc.stdout
    assert [(r.method, r.path, r.auth) for r in state.requests] == [
        ("GET", PR_PATH, f"token {OLD_TOKEN}"),
        ("GET", PR_PATH, f"token {NEW_TOKEN}"),
    ]


@pytest.mark.parametrize("command", ["merge", "merge-when-ready"])
def test_merge_stops_when_status_read_is_refused_after_pr_refresh(
    rotating_credentials: dict[str, str], command: str,
) -> None:
    state = FakeGiteaState(
        get_auth_errors={(PR_PATH, f"token {OLD_TOKEN}"): 401, (STATUS_PATH, f"token {NEW_TOKEN}"): 403},
        status_responses=[{"state": "success"}],
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, command, "1", extra_env=rotating_credentials)
    assert proc.returncode == 1
    assert f"STOP: Gitea refused the token twice (HTTP 403) on {STATUS_PATH}" in proc.stderr
    assert [(r.method, r.path, r.auth) for r in state.requests] == [
        ("GET", PR_PATH, f"token {OLD_TOKEN}"),
        ("GET", PR_PATH, f"token {NEW_TOKEN}"),
        ("GET", STATUS_PATH, f"token {NEW_TOKEN}"),
    ]


def test_merge_when_ready_redacts_old_and_new_tokens_after_refresh(rotating_credentials: dict[str, str]) -> None:
    state = FakeGiteaState(
        get_auth_errors={(PR_PATH, f"token {OLD_TOKEN}"): 401},
        status_responses=[{"state": "success"}],
        merge_code=500,
        merge_body={"message": f"tokens: {OLD_TOKEN} {NEW_TOKEN}"},
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "1", extra_env=rotating_credentials)
    assert proc.returncode == 1
    assert 'merge failed: HTTP 500 {"message": "tokens: [redacted] [redacted]"}' in proc.stdout


@pytest.mark.parametrize("command", ["merge", "merge-when-ready"])
@pytest.mark.parametrize("retry_guard", ["passes", "status-appears", "base-moves"])
def test_no_ci_rechecks_guard_before_busy_retry_with_refreshed_token(
    no_ci_script: Path, rotating_credentials: dict[str, str], command: str, retry_guard: str,
) -> None:
    base = (200, {"commit": {"id": "base123"}})
    state = FakeGiteaState(
        get_auth_errors={
            (path, f"token {OLD_TOKEN}"): 401
            for path in (PR_PATH, STATUS_PATH, BASE_PATH, "/api/v1/repos/o/r/git/trees/base123",
                         "/api/v1/repos/o/r/git/trees/abc123")
        },
        status_responses=[NO_STATUSES, NO_STATUSES],
        branch_responses={"main": [base, base, base]},
        merge_responses=[(405, {"message": "Please try again later"})],
    )
    if retry_guard == "status-appears":
        state.status_responses.append({"total_count": 1})
    if retry_guard == "base-moves":
        state.branch_responses["main"][-1] = (200, {"commit": {"id": "changed"}})

    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, command, "1", "--no-ci", script_path=no_ci_script, extra_env=rotating_credentials)

    expected = [
        ("GET", PR_PATH),
        ("GET", PR_PATH),
        ("GET", BASE_PATH),
        ("GET", "/api/v1/repos/o/r/git/trees/base123?recursive=true"),
        ("GET", "/api/v1/repos/o/r/git/trees/abc123?recursive=true"),
        ("GET", STATUS_PATH),
        ("GET", STATUS_PATH),
        ("GET", BASE_PATH),
        ("POST", MERGE_PATH),
        ("GET", PR_PATH),
        ("GET", STATUS_PATH),
    ]
    if retry_guard != "status-appears":
        expected.append(("GET", BASE_PATH))
    if retry_guard == "passes":
        expected.append(("POST", MERGE_PATH))
        assert proc.returncode == 0, proc.stdout + proc.stderr
    else:
        assert proc.returncode == 1
        assert {
            "status-appears": "STOP: head has 1 CI status",
            "base-moves": "STOP: base main moved",
        }[retry_guard] in proc.stdout
    assert [(r.method, r.path) for r in state.requests] == expected
    assert [r.auth for r in state.requests] == [f"token {OLD_TOKEN}"] + [f"token {NEW_TOKEN}"] * (len(expected) - 1)


def test_merge_when_ready_does_not_retry_merge_post_after_401() -> None:
    state = FakeGiteaState(
        status_responses=[{"state": "success"}],
        merge_code=401,
        merge_body={"message": f"refused token {SECRET_TOKEN}"},
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge-when-ready", "1", "--interval", "0")
    assert proc.returncode == 1
    assert "merge failed: HTTP 401" in proc.stdout
    assert "token refresh" not in proc.stdout
    assert [(r.method, r.path) for r in state.requests] == [
        ("GET", PR_PATH), ("GET", STATUS_PATH), ("POST", MERGE_PATH),
    ]


def test_merge_does_not_retry_merge_post_after_403(rotating_credentials: dict[str, str]) -> None:
    state = FakeGiteaState(
        get_auth_errors={(PR_PATH, f"token {OLD_TOKEN}"): 401},
        status_responses=[{"state": "success"}],
        merge_code=403,
        merge_body={"message": f"refused tokens {OLD_TOKEN} {NEW_TOKEN}"},
    )
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", extra_env=rotating_credentials)
    assert proc.returncode == 1
    assert "merge failed: HTTP 403" in proc.stdout
    assert [(r.method, r.path, r.auth) for r in state.requests] == [
        ("GET", PR_PATH, f"token {OLD_TOKEN}"),
        ("GET", PR_PATH, f"token {NEW_TOKEN}"),
        ("GET", STATUS_PATH, f"token {NEW_TOKEN}"),
        ("POST", MERGE_PATH, f"token {NEW_TOKEN}"),
    ]


def test_every_registered_hook_is_on_the_gate_list() -> None:
    """A hook outside hooks/ used to merge without a clean install. A new one must be added to GATE_PATH_PATTERNS."""
    root = Path(__file__).resolve().parents[1]
    gitea_pr = _gitea_pr_module()
    found = {"scripts/post-merge-hook.sh", "scripts/session-end-check.sh"}      # git hooks, linked by install.sh
    for source in (".claude/settings.json", "scripts/context_pct/install_settings.py", "features/prompt-triggers/install.sh",
                   "features/dcup/install.sh"):
        text = (root / source).read_text().replace('" / "', "/")
        for name in re.findall(r"[\w./-]+\.(?:sh|py)\b", text):
            for folder in (root, (root / source).parent, (root / source).parent.parent):
                for path in (folder / name.lstrip("/"), folder / "scripts" / name.rpartition("scripts/")[2]):
                    if path.is_file():
                        found.add(path.resolve().relative_to(root).as_posix())
    assert {"scripts/skill-link.sh", "scripts/context_pct/prompt_hook.py", "scripts/qfwatch/precompact.py",
            "features/prompt-triggers/skill_router.py", "features/dcup/dcup_guard.py"} <= found
    missing = {path for path in found if not any(gitea_pr._match_gate_pattern(path, p) for p in gitea_pr.GATE_PATH_PATTERNS)}
    assert not missing
