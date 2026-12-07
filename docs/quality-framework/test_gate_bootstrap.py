"""Offline tests for the gate bootstrap procedure."""

import json
from pathlib import Path
from stat import S_IMODE

import pytest

import break_glass
import gate_bootstrap


ROOT = "/api/v1/repos/qf-canary/qf-a2-canary-gates"
PR = f"{ROOT}/pulls/2"
PROTECTIONS = f"{ROOT}/branch_protections"
RULE = {
    "rule_name": "main", "enable_push": False, "required_approvals": 1,
    "recently_added_field": ["preserve me"], "created_at": "old", "updated_at": "old",
}
APPROVAL = {"user": {"login": "bill"}, "commit_id": "head", "state": "APPROVED"}


class FakeAPI:
    def __init__(self):
        self.calls = []
        self.rule = RULE.copy()
        self.reviews = [APPROVAL]
        self.user = "bill"
        self.merge_code = 200
        self.delete_code = 204
        self.lose_delete_reply = False
        self.restore_changes = {}

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            if path == "/api/v1/user":
                return 200, {"login": self.user}
            if path == PR:
                return 200, {"state": "open", "base": {"ref": "main"}, "head": {"sha": "head"}}
            if path == f"{PR}/reviews?limit=50&page=1":
                return 200, self.reviews
            if path == f"{ROOT}/commits/head/status":
                return 200, {"statuses": [{"context": "QF gate / floor", "status": "failure"}]}
            if path == f"{PROTECTIONS}/main":
                return (200, self.rule) if self.rule else (404, None)
        if method == "DELETE" and path == f"{PROTECTIONS}/main":
            if self.delete_code == 204:
                self.rule = None
            if self.lose_delete_reply:
                raise TimeoutError
            return self.delete_code, None
        if method == "POST" and path == f"{PR}/merge":
            assert self.rule is None
            return self.merge_code, None
        if method == "POST" and path == PROTECTIONS:
            assert self.rule is None
            self.rule = {**body, "created_at": "new", "updated_at": "new", **self.restore_changes}
            return 201, self.rule
        pytest.fail(f"Unexpected request {method} {path}")

    @property
    def writes(self):
        return [(method, path, body) for method, path, body in self.calls if method != "GET"]


@pytest.fixture
def api(monkeypatch, tmp_path):
    fake = FakeAPI()
    monkeypatch.setattr(break_glass, "api", fake)
    monkeypatch.setattr(break_glass, "get_token", lambda url: "secret-token")
    monkeypatch.setattr(break_glass, "_state_root", lambda: tmp_path)
    return fake


def run(*options):
    return gate_bootstrap.main(["qf-canary/qf-a2-canary-gates", "2", "Fix the gate", *options])


@pytest.mark.parametrize("options", [(), ("--apply",)])
def test_refuses_to_run_as_the_agent_user(api, monkeypatch, capsys, options):
    monkeypatch.setattr(gate_bootstrap, "running_user", lambda: "agent")
    assert run(*options) == 2
    assert "runs only as William" in capsys.readouterr().err
    assert api.calls == []   # refused before any API call, dry run included


def test_dry_run_changes_nothing(api, tmp_path, capsys):
    assert run() == 0
    assert api.writes == []
    assert api.rule == RULE
    assert not list((tmp_path / "break-glass").iterdir())
    assert not (tmp_path / "break-glass.log").exists()
    out = capsys.readouterr().out
    assert "QF gate / floor: failure" in out
    assert "DRY RUN" in out
    assert "secret-token" not in out


@pytest.mark.parametrize("reviews", [
    [], [{**APPROVAL, "commit_id": "old"}], [{**APPROVAL, "stale": True}],
    [{**APPROVAL, "dismissed": True}], [{**APPROVAL, "user": {"login": "agent-bot"}}],
])
def test_refuses_missing_or_inactive_exact_head_approval(api, reviews):
    api.reviews = reviews
    assert run("--apply") == 2
    assert api.writes == []


def test_refuses_non_bill_credentials(api):
    api.user = "agent-bot"
    assert run("--apply") == 2
    assert api.writes == []


def test_delete_refusal_aborts(api, tmp_path):
    api.delete_code = 403
    assert run("--apply") == 2
    assert api.writes == [("DELETE", f"{PROTECTIONS}/main", None)]
    assert api.rule == RULE
    assert not (tmp_path / "break-glass.log").exists()


@pytest.mark.parametrize(("merge_code", "expected"), [(200, 0), (405, 1)])
def test_apply_restores_and_logs(api, tmp_path, merge_code, expected):
    api.merge_code = merge_code
    assert run("--apply") == expected
    restore_body = {key: value for key, value in RULE.items() if key not in ("created_at", "updated_at")}
    assert api.writes == [
        ("DELETE", f"{PROTECTIONS}/main", None),
        ("POST", f"{PR}/merge", {
            "Do": "merge", "head_commit_id": "head",
            "MergeMessageField": "Merged-by: gate_bootstrap.py\nReason: Fix the gate",
        }),
        ("POST", PROTECTIONS, restore_body),
    ]
    assert api.calls[-1] == ("GET", f"{PROTECTIONS}/main", None)
    log = tmp_path / "break-glass.log"
    line, = log.read_text().splitlines()
    record = json.loads(line)
    saved_rule = Path(record["saved_rule"])
    assert json.loads(saved_rule.read_text()) == RULE
    assert S_IMODE(saved_rule.stat().st_mode) == 0o600
    assert S_IMODE(saved_rule.parent.stat().st_mode) == 0o700
    assert S_IMODE(log.stat().st_mode) == 0o600
    assert record.pop("time").endswith("Z")
    assert record == {
        "owner": "qf-canary", "repo": "qf-a2-canary-gates", "pr": 2, "head": "head",
        "kind": "gate-bootstrap", "merged": merge_code == 200, "rule_restored": True,
        "reason": "Fix the gate", "saved_rule": str(saved_rule),
    }


def test_restore_mismatch(api, tmp_path, capsys):
    api.restore_changes = {"required_approvals": 0, "unexpected_field": True}
    assert run("--apply") == 3
    assert "required_approvals, unexpected_field" in capsys.readouterr().err
    record = json.loads((tmp_path / "break-glass.log").read_text())
    assert record["merged"] is True
    assert record["rule_restored"] is False


def test_lost_delete_reply_restores_without_merging(api):
    api.lose_delete_reply = True
    assert run("--apply") == 1
    assert [(method, path) for method, path, _ in api.writes] == [
        ("DELETE", f"{PROTECTIONS}/main"), ("POST", PROTECTIONS),
    ]
