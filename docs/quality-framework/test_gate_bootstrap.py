"""Offline tests for the gate bootstrap procedure."""

import json
import os
import signal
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
    "approvals_whitelist_username": ["bill"], "recently_added_field": ["preserve me"], "created_at": "old", "updated_at": "old",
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
        self.delete_removes_rule = False
        self.delete_changes = {}
        self.drop_fields = ()
        self.ignore_patch = False
        self.create_failures = 0
        self.on_merge = lambda: None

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
            if self.delete_code == 204 or self.delete_removes_rule:
                self.rule = None
            elif self.delete_changes:
                self.rule = {**self.rule, **self.delete_changes}
            if self.lose_delete_reply:
                raise TimeoutError
            return self.delete_code, None
        if method == "POST" and path == f"{PR}/merge":
            assert self.rule is None
            self.on_merge()
            return self.merge_code, None
        if method == "POST" and path == PROTECTIONS:
            if self.create_failures:
                self.create_failures -= 1
                return 503, None
            if self.rule is not None:
                return 409, None
            self.rule = {**body, "created_at": "new", "updated_at": "new", **self.restore_changes}
            for key in self.drop_fields:
                self.rule.pop(key)
            return 201, self.rule
        if method == "PATCH" and path == f"{PROTECTIONS}/main":
            if not self.ignore_patch:
                self.rule = {**self.rule, **body}
            return 200, self.rule
        pytest.fail(f"Unexpected request {method} {path}")

    @property
    def writes(self):
        return [(method, path, body) for method, path, body in self.calls if method != "GET"]


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("QF_WILLIAM_UID", str(os.geteuid()))
    monkeypatch.setattr(gate_bootstrap, "running_user", lambda: "bill")
    fake = FakeAPI()
    monkeypatch.setattr(break_glass, "api", fake)
    monkeypatch.setattr(break_glass, "get_token", lambda url: "secret-token")
    monkeypatch.setattr(break_glass, "_state_root", lambda: tmp_path)
    return fake


def run(*options, pause=lambda _: None):
    return gate_bootstrap.main(["qf-canary/qf-a2-canary-gates", "2", "Fix the gate", *options], pause=pause)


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


def test_delete_refusal_aborts(api, tmp_path, capsys):
    api.delete_code = 500
    assert run("--apply") == 2
    assert api.writes == [("DELETE", f"{PROTECTIONS}/main", None)]
    assert api.rule == RULE
    assert not (tmp_path / "break-glass.log").exists()
    assert_recovery(tmp_path, capsys)


@pytest.mark.parametrize(("merge_code", "expected"), [(200, 0), (405, 1)])
def test_apply_restores_and_logs(api, tmp_path, capsys, merge_code, expected):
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
    assert_recovery(tmp_path, capsys)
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


@pytest.mark.parametrize("ignore_patch", [False, True])
def test_restore_repairs_dropped_and_normalized_fields(api, tmp_path, capsys, ignore_patch):
    api.drop_fields = ("approvals_whitelist_username",)
    api.restore_changes = {"required_approvals": 0}
    api.ignore_patch = ignore_patch
    assert run("--apply") == (3 if ignore_patch else 0)
    assert api.writes[-1] == ("PATCH", f"{PROTECTIONS}/main", {
        "approvals_whitelist_username": ["bill"], "required_approvals": 1,
    })
    assert api.calls[-1] == ("GET", f"{PROTECTIONS}/main", None)
    captured = assert_recovery(tmp_path, capsys)
    record = json.loads((tmp_path / "break-glass.log").read_text())
    assert record["merged"] is True
    assert record["rule_restored"] is not ignore_patch
    if ignore_patch:
        assert "approvals_whitelist_username, required_approvals" in captured.err
    else:
        assert "RESTORED OK" in captured.out


def test_lost_delete_reply_restores_without_merging(api):
    api.lose_delete_reply = True
    assert run("--apply") == 1
    assert [(method, path) for method, path, _ in api.writes] == [
        ("DELETE", f"{PROTECTIONS}/main"), ("POST", PROTECTIONS),
    ]


def assert_recovery(tmp_path, capsys):
    saved, = (tmp_path / "break-glass").glob("*.json")
    captured = capsys.readouterr()
    assert f"restore by hand: PATCH {PROTECTIONS}/main or POST {PROTECTIONS} with {saved}" in captured.err
    assert "/qf-canary/qf-a2-canary-gates/settings/branches" in captured.err
    return captured


@pytest.mark.parametrize("fallback", [False, True])
def test_sigterm_during_merge_restores_before_exiting(api, tmp_path, capsys, monkeypatch, fallback):
    if fallback:
        monkeypatch.delattr(signal, "pthread_sigmask", raising=False)

    def terminate():
        signal.raise_signal(signal.SIGTERM)
        if not fallback:
            assert signal.SIGTERM in signal.sigpending()

    api.on_merge = terminate
    assert run("--apply") == 128 + signal.SIGTERM
    assert api.calls[-1] == ("GET", f"{PROTECTIONS}/main", None)
    assert "RESTORED OK" in assert_recovery(tmp_path, capsys).out


def test_delete_error_with_missing_rule_restores_without_merge(api, tmp_path, capsys):
    api.delete_code = 500
    api.delete_removes_rule = True
    assert run("--apply") == 1
    assert [(method, path) for method, path, _ in api.writes] == [
        ("DELETE", f"{PROTECTIONS}/main"), ("POST", PROTECTIONS),
    ]
    assert "RESTORED OK" in assert_recovery(tmp_path, capsys).out


def test_restore_retries_with_backoff(api):
    api.create_failures = 3
    delays = []
    assert run("--apply", pause=delays.append) == 0
    assert delays == [0.5, 1, 2]
    assert sum(method == "POST" and path == PROTECTIONS for method, path, _ in api.writes) == 4


@pytest.mark.parametrize("configured", [str(os.geteuid() + 1), "", "+1", "123x"])
def test_refuses_nonmatching_or_malformed_uid(api, monkeypatch, configured):
    monkeypatch.setenv("QF_WILLIAM_UID", configured)
    assert run("--apply") == 2
    assert api.calls == []


def test_matching_uid_proceeds(api):
    assert run() == 0
    assert api.calls[0][:2] == ("GET", "/api/v1/user")


def test_reports_recovery_if_log_write_raises(api, tmp_path, capsys, monkeypatch):
    def fail_log(record):
        raise OSError

    monkeypatch.setattr(break_glass, "_append_log", fail_log)
    with pytest.raises(OSError):
        run("--apply")
    assert "RESTORED OK" in assert_recovery(tmp_path, capsys).out


def test_delete_error_with_changed_rule_repairs_without_merge(api, tmp_path, capsys):
    api.delete_code = 500
    api.delete_changes = {"required_approvals": 0}
    assert run("--apply") == 1
    assert api.writes[-1] == ("PATCH", f"{PROTECTIONS}/main", {"required_approvals": 1})
    assert all(path != f"{PR}/merge" for _, path, _ in api.writes)
    assert "RESTORED OK" in assert_recovery(tmp_path, capsys).out


def test_uid_defaults_to_checkout_git_owner(api, monkeypatch):
    monkeypatch.delenv("QF_WILLIAM_UID")
    git_dir = Path(gate_bootstrap.__file__).resolve().parents[2] / ".git"
    assert gate_bootstrap.william_uid() == git_dir.stat().st_uid
