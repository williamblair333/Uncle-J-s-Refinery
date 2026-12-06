"""Tests for scripts/gitea_pr.py using a scriptable local HTTP server."""

from __future__ import annotations

import http.server
import json
import os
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


def _init_git_repo_with_origin(root: Path) -> Path:
    """Create a bare origin repo (branch main) and a clean clone with an initial commit."""
    bare = root / "origin.git"
    clone = root / "clone"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(bare), str(clone)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=clone, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=clone, check=True, capture_output=True)
    (clone / "README.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=clone, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=clone, check=True, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=clone, check=True, capture_output=True)
    return clone


@pytest.fixture(scope="module", autouse=True)
def _default_repo_cwd(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """Provide a clean temp clone as default cwd so existing tests don't depend on caller cwd."""
    global _DEFAULT_CWD
    _DEFAULT_CWD = _init_git_repo_with_origin(tmp_path_factory.mktemp("default_repo"))
    yield
    _DEFAULT_CWD = None


def _make_repo_with_branch(
    tmp_path: Path, files: dict[str, str], branch: str = "feat/x"
) -> tuple[Path, str]:
    """Create a bare origin + clone, switch to branch, commit files, return (clone, head_sha)."""
    clone = _init_git_repo_with_origin(tmp_path)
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
    assert merge_posts[0].body == {"Do": "merge", "head_commit_id": "deadbeef"}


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


@pytest.fixture
def no_ci_script(tmp_path: Path) -> Path:
    script = tmp_path / "scripts" / SCRIPT_PATH.name
    script.parent.mkdir()
    shutil.copyfile(SCRIPT_PATH, script)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "gitea-no-ci-repos.txt").write_text("o/r\n", encoding="utf-8")
    return script


@pytest.mark.parametrize("allowlist", [None, "# o/r\n\nother/repo\n"], ids=["missing", "unlisted"])
def test_merge_no_ci_requires_listed_repo(no_ci_script: Path, allowlist: str | None) -> None:
    config = no_ci_script.parent.parent / "config" / "gitea-no-ci-repos.txt"
    if allowlist is None:
        config.unlink()
    else:
        config.write_text(allowlist, encoding="utf-8")

    state = FakeGiteaState()
    with FakeGiteaServer(state) as srv:
        proc = run_cli(srv, "merge", "1", "--no-ci", script_path=no_ci_script)
    assert proc.returncode == 1
    assert "STOP: --no-ci is not allowed for o/r; add it to config/gitea-no-ci-repos.txt" in proc.stdout
    assert [(r.method, r.path) for r in state.requests] == [("GET", "/api/v1/repos/o/r/pulls/1")]


def test_merge_no_ci_repo_allowlist_entries() -> None:
    config = SCRIPT_PATH.parent.parent / "config" / "gitea-no-ci-repos.txt"
    entries = {line.partition("#")[0].strip() for line in config.read_text(encoding="utf-8").splitlines()}
    assert {"bill/autark", "bill/qf-voice"} <= entries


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
    config = no_ci_script.parent.parent / "config" / "gitea-no-ci-repos.txt"
    config.write_text(f"# Repositories allowed to skip CI\n\n  {repo_entry}  # opt-in\n", encoding="utf-8")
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
    assert merge_posts[0].body == {"Do": "merge", "head_commit_id": "abc123"}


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
    assert "STOP: CI state is pending" in proc.stdout
    assert not any(r.method == "POST" for r in state.requests)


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
    ],
    ids=["retries", "already-landed", "protected-files", "exhausted", "head-changed", "closed"],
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
    assert [req.body for req in posts] == [{"Do": "merge", "head_commit_id": "abc123"}] * post_count
    retry_notes = [line for line in proc.stdout.splitlines() if line.startswith("merge retried")]
    assert retry_notes == (
        [f"merge retried {post_count - 1} time(s) after Gitea said try again later"] if post_count > 1 else []
    )
    pr_reads = [req for req in state.requests if req.path == "/api/v1/repos/o/r/pulls/1"]
    assert len(pr_reads) == 1 + sum(message is not None for message in messages)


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
    assert "python3 features/product-quality/first_run_gate.py ." in proc.stdout
    assert not any(r.method == "POST" and r.path.endswith("/pulls") for r in state.requests)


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
