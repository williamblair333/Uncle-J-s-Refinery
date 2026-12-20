import json
import subprocess
import tomllib
from pathlib import Path

import pytest

from scripts import qf_drift_audit as drift
from scripts.qf_onboard import qf_onboard as onboard

CONFIG = tomllib.loads(Path(onboard.CONFIG).read_text())
RULE = dict(enable_push=False, enable_force_push=False, block_admin_merge_override=True,
            enable_merge_whitelist=True, merge_whitelist_usernames=["bill", "qf-merger"],
            protected_file_patterns=".gitea/workflows/**;.github/workflows/**;.quality/**")


DENIAL = b'{"message":"token does not have at least one of required scope(s), required=[write:repository], token scope=read:repository,read:user"}'


@pytest.mark.parametrize("status,data", [
    (200, DENIAL), (422, b""), (403, b"forbidden"), (403, b'{"message":"unrelated"}'),
    (403, DENIAL.replace(b"read:user", b"write:user")),
    (403, DENIAL.replace(b"read:repository", b"write:repository")),
    (403, DENIAL.replace(b"read:user", b"read:user,write:issue")),
])
def test_reject_unproven_token(status, data, tmp_path, monkeypatch):
    path = tmp_path / "token"
    monkeypatch.setattr(onboard.getpass, "getpass", lambda prompt: "candidate")
    monkeypatch.setattr(onboard, "probe", lambda url, token, method, *args:
                        (200, b"[]") if method == "GET" else (status, data))
    with pytest.raises(SystemExit):
        onboard.ensure_drift_token({"drift_token": str(path)}, "https://forge.test")
    assert not path.exists()


def test_probe_requires_pinned_https(monkeypatch):
    from unittest.mock import Mock
    client = Mock()
    monkeypatch.setattr(onboard, "HTTPSConnection", client)
    monkeypatch.setenv("QF_DRIFT_GITEA", "https://fake.test")
    with pytest.raises(ValueError, match="HTTPS"):
        onboard.probe("http://forge.test", "candidate", "GET", "/user")
    onboard.probe("https://forge.test:8443/git/", "candidate", "GET", "/user")
    client.assert_called_once_with("forge.test:8443", timeout=20)
    assert client.return_value.request.call_args.args[1] == "/git/api/v1/user"


def test_install_and_skip_verified_token(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = Path(CONFIG["drift_token"]).expanduser()
    path.parent.mkdir(parents=True)
    path.write_text("expired")
    calls = []
    def probe(url, token, method, endpoint, body=None):
        calls.append(method)
        if method == "GET":
            assert endpoint == "/user/repos?limit=50&page=1"
            return (401 if token == "expired" else 200), b"[]"
        assert endpoint.endswith("/branch_protections") and body == b"{"
        return 403, DENIAL
    monkeypatch.setattr(onboard, "probe", probe)
    answers = iter(["replacement"])
    monkeypatch.setattr(onboard.getpass, "getpass", lambda prompt: next(answers))
    onboard.ensure_drift_token(CONFIG, "https://forge.test")
    assert path.read_text() == "replacement\n"
    assert path.stat().st_mode & 0o777 == 0o600
    onboard.ensure_drift_token(CONFIG, "https://forge.test")
    assert calls == ["GET", "GET", "POST", "GET", "POST"]
    assert "replacement" not in capsys.readouterr().out


class Forge:
    def __init__(self):
        self.repos = {name: dict(name=name, default_branch=branch, owner={"login": "bill"}, archived=False)
                      for name, branch in [("new", "trunk"), ("old", "main"), ("listed", "main")]}
        self.rules = {"listed": RULE.copy()}
        self.access = {f"/repos/bill/listed/collaborators/{user}": {"permission": "write"}
                       for user in ("qf-merger", "agent-bot")}
        self.readbacks = []
        self.writes = []

    def __call__(self, method, path, body=None, missing=False):
        if path.startswith("/user/repos?"):
            assert method == "GET"
            return list(self.repos.values()) if path.endswith("page=1") else []
        name = path.split("/")[3]
        repo = self.repos[name]
        root = "/repos/bill/" + name
        if method != "GET":
            self.writes.append((method, path, body))
            if method == "PUT":
                self.access[path] = body
            elif path == root:
                repo.update(body)
            else:
                self.rules.setdefault(name, {}).update(body)
        elif path == root:
            return repo
        elif "/branches?" in path:
            assert name != "listed"
            page = int(path.split("=")[-1])
            if page <= 2:
                return [{"name": str(page), "commit": {"id": name + str(page)}}]
            return []
        elif "/commits?" in path:
            assert "since=2026-07-24T23%3A59%3A59%2B00%3A00" in path
            return [{}] if "sha=new2" in path else []
        elif path.endswith("/permission"):
            target = path.removesuffix("/permission")
            if not missing:
                self.readbacks.append(target)
            return self.access.get(target)
        elif path.endswith("/branch_protections/" + repo["default_branch"]):
            return self.rules.get(name)
        else:
            raise AssertionError(path)


def execute(api, state, mode="apply"):
    onboard.run(mode, api, drift, dict(CONFIG, archive=["old", "empty"], tiers={"new": "tool"}), {"listed"}, state)


def test_archive_selection(tmp_path, capsys):
    api = Forge()
    config = dict(CONFIG, archive=["new", "listed"])
    onboard.run("plan", api, drift, config, {"listed"}, tmp_path)
    assert "old main dormant candidate (not archived; add to config archive list)" in capsys.readouterr().out
    onboard.run("apply", api, drift, config, {"LISTED"}, tmp_path)
    output = capsys.readouterr().out
    assert "new trunk archive skipped" in output and "Archive: (none)" in output
    assert not api.writes


def test_unavailable_archive_history(tmp_path, capsys):
    api = Forge()
    def fail(method, path, *args, **kwargs):
        if "/old/branches?" in path:
            raise RuntimeError
        return api(method, path, *args, **kwargs)
    execute(fail, tmp_path)
    assert "old main archive skipped (history unavailable)" in capsys.readouterr().out
    assert not api.repos["old"]["archived"]


def test_partial_run_preserves_pending(tmp_path):
    manifest = tmp_path / "qfonboard-tiers.json"
    manifest.write_text(json.dumps({"tiers": {}, "drift_list_add": ["earlier", "LISTED"]}))
    api = Forge()
    def fail(method, path, *args, **kwargs):
        if method == "PATCH":
            raise RuntimeError
        return api(method, path, *args, **kwargs)
    with pytest.raises(RuntimeError):
        execute(fail, tmp_path)
    assert json.loads(manifest.read_text())["drift_list_add"] == ["earlier", "new"]


@pytest.mark.parametrize("restricted", [True, False])
def test_push_whitelist(tmp_path, restricted):
    api = Forge()
    api.repos = {"listed": api.repos["listed"]}
    previous = dict(enable_push=True, enable_push_whitelist=restricted,
                    push_whitelist_deploy_keys=False, push_whitelist_usernames=["alice"])
    api.rules["listed"].update(previous)
    execute(api, tmp_path)
    if restricted:
        assert not api.writes
    else:
        assert api.writes[0][2] == {"enable_push": False}
        events = map(json.loads, (tmp_path / "qfonboard.jsonl").read_text().splitlines())
        assert next(event[-1] for event in events if event[2] == "PATCH") == previous


def test_empty_and_archive_summary(tmp_path, capsys):
    api = Forge()
    api.repos["empty"] = dict(api.repos["old"], name="empty")
    api.repos["skip"] = dict(api.repos["old"], name="skip", archived=True)

    def forge(method, path, **kwargs):
        if path.startswith("/repos/bill/empty/branches?"):
            return []
        return api(method, path, **kwargs)

    execute(forge, tmp_path, "plan")
    output = capsys.readouterr().out
    assert "empty main dormant (empty)" in output
    assert output.splitlines()[-2:] == [
        "Summary: governed=1 needs-onboard=1 dormant=2 exempt=1",
        "Archive: empty, old"]


def test_listed_missing_agent(tmp_path):
    api = Forge()
    path = "/repos/bill/listed/collaborators/agent-bot"
    del api.access[path]
    assert onboard.classify(api, drift, api.repos["listed"], {"listed"}, CONFIG) == (
        "needs-onboard", [("PUT", path, {"permission": "write"}, {})])
    onboard.run("apply", api, drift, CONFIG, {"LISTED"}, tmp_path)
    assert api.access[path] == {"permission": "write"}
    manifest = json.loads((tmp_path / "qfonboard-tiers.json").read_text())
    assert "listed" not in manifest["tiers"]
    assert "listed" not in manifest["drift_list_add"]


def test_patch_verified_before_agent_grant(tmp_path):
    api = Forge()
    api.repos = {"listed": api.repos["listed"]}
    api.access.clear()
    api.rules["listed"]["merge_whitelist_usernames"] = ["bill"]
    events = []

    def record(method, path, *args, **kwargs):
        if method != "GET" or ("/branch_protections/" in path and not kwargs.get("missing")):
            events.append((method, path.split("/")[-1]))
        return api(method, path, *args, **kwargs)

    execute(record, tmp_path)
    assert events == [("PUT", "qf-merger"), ("PATCH", "main"),
                      ("GET", "main"), ("PUT", "agent-bot")]


def test_plan_apply_and_repeat(tmp_path, capsys):
    api = Forge()
    execute(api, tmp_path, "plan")
    output = capsys.readouterr().out
    for line in ("new trunk needs-onboard", "old main dormant", "listed main governed"):
        assert line in output
    assert not api.writes and not list(tmp_path.iterdir())
    execute(api, tmp_path)
    output = capsys.readouterr().out
    assert output.index("Archive: old") < output.index("old PATCH")
    assert api.writes == [
        ("PUT", "/repos/bill/new/collaborators/qf-merger", {"permission": "write"}),
        ("POST", "/repos/bill/new/branch_protections", dict(RULE, rule_name="trunk")),
        ("PUT", "/repos/bill/new/collaborators/agent-bot", {"permission": "write"}),
        ("PATCH", "/repos/bill/old", {"archived": True})]
    assert api.readbacks == [path for method, path, _ in api.writes if method == "PUT"]
    manifest = tmp_path / "qfonboard-tiers.json"
    expected = {"tiers": {"new": "tool"}, "drift_list_add": ["new"]}
    assert json.loads(manifest.read_text()) == expected
    api.writes.clear()
    execute(api, tmp_path)
    assert not api.writes
    assert json.loads(manifest.read_text()) == expected


@pytest.mark.parametrize("flag", ["mirror", "fork", "archived"])
def test_exempt(flag):
    repo = {"name": "clone", flag: True}
    assert onboard.classify(None, drift, repo, set(), CONFIG) == ("exempt", [])


def test_preserve_other_settings(tmp_path):
    api = Forge()
    api.repos = {"listed": api.repos["listed"]}
    api.rules["listed"].update(enable_push=True, required_approvals=2,
                               merge_whitelist_usernames=["alice"], protected_file_patterns="extra")
    execute(api, tmp_path)
    assert api.writes == [("PATCH", "/repos/bill/listed/branch_protections/main", {
        "enable_push": False, "merge_whitelist_usernames": ["alice", "bill", "qf-merger"],
        "protected_file_patterns": RULE["protected_file_patterns"] + ";extra"})]
    assert api.rules["listed"]["required_approvals"] == 2


def test_failure_stops(tmp_path, capsys):
    api = Forge()

    def fail(method, path, *args, **kwargs):
        assert "/listed" not in path
        if method == "PATCH":
            raise RuntimeError
        return api(method, path, *args, **kwargs)

    with pytest.raises(RuntimeError):
        execute(fail, tmp_path)
    assert "Stopped at old completed ['new']" in capsys.readouterr().out
    events = [json.loads(line)[1:] for line in (tmp_path / "qfonboard.jsonl").read_text().splitlines()]
    assert ["new", "done"] in events and events[-1][:2] == ["old", "PATCH"]


def test_inventory_filters_other_owners_and_paginates():
    def get(path):
        page = int(path.split("=")[-1])
        return [{"owner": {"login": "bill" if page == 2 else "someone"}, "name": str(page)}] if page < 3 else []
    assert [repo["name"] for repo in drift.owned(get)] == ["2"]


def test_readback_failure_stops_before_archive(tmp_path):
    api = Forge()

    def drop_user(method, path, *args, **kwargs):
        result = api(method, path, *args, **kwargs)
        if method == "POST":
            api.rules["new"]["merge_whitelist_usernames"] = ["bill"]
        return result

    with pytest.raises(RuntimeError, match="readback"):
        execute(drop_user, tmp_path)
    assert not api.repos["old"]["archived"]
    assert "/repos/bill/new/collaborators/agent-bot" not in api.access


def test_wrapper_keeps_checkout_guards(tmp_path):
    from scripts.qf_onboard import make_qfonboard as builder

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True)

    git("init", "-q")
    template = "scripts/qf_bg/qfbg-wrapper.sh"
    for rel in builder.FILES + (template,):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(Path(rel).read_bytes() if rel == template else b"fixture")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "fixture")
    shell = builder.render(tmp_path)
    subprocess.run(["bash", "-n"], input=shell, text=True, check=True)
    assert "=== START QFONBOARD" in shell and "=== DONE QFONBOARD" in shell
    assert "plan || $1 == apply" in shell and "checkout mismatch: HEAD" in shell
    assert all(rel in shell for rel in builder.FILES)
    (tmp_path / onboard.CONFIG).write_text("dirty")
    with pytest.raises(ValueError):
        builder.render(tmp_path)
