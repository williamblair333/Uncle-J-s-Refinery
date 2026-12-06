"""Tests for scripts/gitea_pr.py using a scriptable local HTTP server."""

from __future__ import annotations

import http.server
import json
import os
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
    open_pulls: list[dict[str, Any]] = field(default_factory=list)
    compare_response: dict[str, Any] = field(default_factory=lambda: {"total_commits": 1})
    created_pr: dict[str, Any] = field(default_factory=lambda: {"number": 42})
    merge_code: int = 200
    merge_body: dict[str, Any] = field(default_factory=lambda: {"merged": True})
    compare_delay: float = 0.0
    requests: list[RecordedRequest] = field(default_factory=list)
    _pr_idx: int = 0
    _status_idx: int = 0

    def next_pr(self) -> dict[str, Any]:
        if not self.pr_responses:
            return {"number": 1, "state": "open", "mergeable": True, "merged": False, "head": {"sha": "abc123"}}
        idx = min(self._pr_idx, len(self.pr_responses) - 1)
        self._pr_idx += 1
        return self.pr_responses[idx]

    def next_status(self) -> dict[str, Any]:
        if not self.status_responses:
            return {"state": "success"}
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
                if "/compare/" in parsed.path:
                    if state.compare_delay > 0:
                        time.sleep(state.compare_delay)
                    self._send_json(200, state.compare_response)
                elif parsed.path == "/api/v1/repos/o/r/pulls" and "state=open" in parsed.query:
                    self._send_json(200, state.open_pulls)
                elif parsed.path.startswith("/api/v1/repos/o/r/pulls/"):
                    self._send_json(200, state.next_pr())
                elif parsed.path.startswith("/api/v1/repos/o/r/commits/") and parsed.path.endswith("/status"):
                    self._send_json(200, state.next_status())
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


def run_cli(server: FakeGiteaServer, *cli_args: str) -> subprocess.CompletedProcess[str]:
    """Run scripts/gitea_pr.py as a subprocess and verify secret hygiene."""
    env = os.environ.copy()
    env["GITEA_URL"] = server.base_url
    env["GITEA_REPO"] = "o/r"
    env["GITEA_TOKEN"] = SECRET_TOKEN
    proc = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *cli_args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert SECRET_TOKEN not in proc.stdout
    assert SECRET_TOKEN not in proc.stderr
    assert server.state.requests
    assert all(req.auth == f"token {SECRET_TOKEN}" for req in server.state.requests)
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
