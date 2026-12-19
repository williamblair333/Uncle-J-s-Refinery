"""qfmc protection() against the REAL Gitea image the live server runs.

12-18 13:13: ~/qfmc apply failed "protection readback did not match" on Refinery. qfmc sent
approvals_whitelist_usernames (plural); Gitea's field is approvals_whitelist_username, so it
ignored the whitelist and left required_approvals=1 with nobody allowed to approve. The fake
Gitea in test_qfmc.py accepted any key, which hid it. Since then qfmc leaves approvals alone
(manager 12-18, option 2). This test PATCHes and reads back on a throwaway container of the
same image: qf-merger joins the merge whitelist, approvals stay exactly as they were.

Skips when docker or the image is missing (CI job containers have no docker): run it locally.
"""
import base64
import json
import secrets
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from scripts.qf_merge import qfmc as q

IMAGE = "docker.gitea.com/gitea:28.4.0"
REPO = "Uncle-J-s-Refinery"
APPROVED = "approved-repo"


def _docker(*args, check=True):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def _have_image():
    if not shutil.which("docker"):
        return False
    try:
        return _docker("image", "inspect", IMAGE, check=False).returncode == 0
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _have_image(), reason=f"needs docker and {IMAGE}")


def _call(url, auth, method, path, body=None):
    req = urllib.request.Request(url + "/api/v1" + path, method=method,
                                 headers={"Authorization": auth, "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=20) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


@pytest.fixture(scope="module")
def gitea():
    name = "qfmc-real-" + secrets.token_hex(4)
    _docker("run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::3000",
            "-e", "GITEA__security__INSTALL_LOCK=true",
            "-e", "GITEA__database__DB_TYPE=sqlite3",
            "-e", "GITEA__service__DISABLE_REGISTRATION=true",
            IMAGE)
    try:
        port = _docker("port", name, "3000/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        url = f"http://127.0.0.1:{port}"
        for _ in range(120):
            try:
                with urllib.request.urlopen(url + "/api/healthz", timeout=2):
                    break
            except (urllib.error.URLError, ConnectionError, OSError):
                time.sleep(0.5)
        else:
            pytest.fail("throwaway gitea never became healthy")
        password = "Pw-" + secrets.token_hex(12)
        for user, admin in (("bill", True), (q.USER, False)):
            args = ["exec", "-u", "git", name, "gitea", "admin", "user", "create",
                    "--username", user, "--password", password,
                    "--email", f"{user}@example.invalid", "--must-change-password=false"]
            if admin:
                args.append("--admin")
            _docker(*args)
        auth = "Basic " + base64.b64encode(f"bill:{password}".encode()).decode()
        for repo in (REPO, APPROVED):
            _call(url, auth, "POST", "/user/repos", {"name": repo, "auto_init": True, "default_branch": "main"})
            _call(url, auth, "PUT", f"/repos/bill/{repo}/collaborators/{q.USER}", {"permission": "write"})
        # Refinery's pre-qfmc protection (break-glass record of #796): bill merges, no approvals.
        _call(url, auth, "POST", f"/repos/bill/{REPO}/branch_protections",
              {"rule_name": "main", "enable_merge_whitelist": True,
               "merge_whitelist_usernames": ["bill"], "required_approvals": 0})
        # A repo that already requires bill's approval, set with Gitea's real (singular) field.
        _call(url, auth, "POST", f"/repos/bill/{APPROVED}/branch_protections",
              {"rule_name": "main", "enable_merge_whitelist": True, "merge_whitelist_usernames": ["bill"],
               "required_approvals": 1, "enable_approvals_whitelist": True,
               "approvals_whitelist_username": ["bill"]})
        yield url, auth, password
    finally:
        _docker("rm", "-f", name, check=False)


@pytest.mark.parametrize("repo,approvals", [
    (REPO, (0, False, [])),
    (APPROVED, (1, True, ["bill"])),
])
def test_apply_adds_merger_and_leaves_approvals_on_real_gitea(gitea, monkeypatch, repo, approvals):
    url, auth, _ = gitea
    root = f"/repos/bill/{repo}"
    monkeypatch.setattr(q, "URL", url)
    before = _call(url, auth, "GET", root + "/branch_protections/main")
    # The field names qfmc compares exist in what Gitea returns (a typo reads as None forever).
    assert set(q.APPROVAL_FIELDS) <= set(before)
    q.protection(auth, root, "apply")  # raises ApplyError when the readback does not match
    rule = _call(url, auth, "GET", root + "/branch_protections/main")
    assert set(rule["merge_whitelist_usernames"]) == {"bill", q.USER}
    assert rule["enable_merge_whitelist"] is True
    got = (rule["required_approvals"], rule["enable_approvals_whitelist"], rule["approvals_whitelist_username"] or [])
    assert got == approvals
    # A second apply finds nothing to change; rollback takes qf-merger out and nothing else.
    assert q.protection(auth, root, "apply") is True
    q.protection(auth, root, "rollback")
    after = _call(url, auth, "GET", root + "/branch_protections/main")
    assert after["merge_whitelist_usernames"] == ["bill"]
    assert {k: after[k] for k in q.APPROVAL_FIELDS} == {k: before[k] for k in q.APPROVAL_FIELDS}


# ---- protected-file probe (12-18 13:40: the live canary's REQUIRED STATUS CHECKS refused the probe merge with
# "Not all required status checks successful", so the probe never reached the protected-file check) ----

class _Journal:
    def __init__(self):
        self.inventory, self.entries, self.step = {}, [], ""

    def record(self, entry):
        self.entries.append(entry)


def _canary(url, auth, password, name, patterns):
    """An org repo shaped like qf-canary/qf-restore-canary: required status checks, protected files, merger whitelisted."""
    org = "qf-canary"
    try:
        _call(url, auth, "POST", "/orgs", {"username": org})
    except urllib.error.HTTPError as exc:
        if exc.code != 422:   # the org already exists (second canary)
            raise
    _call(url, auth, "POST", f"/orgs/{org}/repos", {"name": name, "auto_init": True, "default_branch": "main"})
    _call(url, auth, "PUT", f"/repos/{org}/{name}/collaborators/{q.USER}", {"permission": "write"})
    _call(url, auth, "POST", f"/repos/{org}/{name}/branch_protections",
          {"rule_name": "main", "enable_status_check": True, "status_check_contexts": ["qf-gate / gate (pull_request)"],
           "protected_file_patterns": patterns, "enable_merge_whitelist": True,
           "merge_whitelist_usernames": ["bill", q.USER]})
    merger = "Basic " + base64.b64encode(f"{q.USER}:{password}".encode()).decode()
    token = _call(url, merger, "POST", f"/users/{q.USER}/tokens",
                  {"name": "probe-" + secrets.token_hex(3), "scopes": ["write:repository", "read:user"]})["sha1"]
    return f"{org}/{name}", token


def _closed_and_deleted(url, auth, repo, journal):
    assert journal.inventory["probe"] == {}, "probe inventory not cleared"
    pulls = _call(url, auth, "GET", f"/repos/{repo}/pulls?state=all")
    assert pulls and all(p["state"] == "closed" and not p["merged"] for p in pulls)
    branches = [b["name"] for b in _call(url, auth, "GET", f"/repos/{repo}/branches")]
    assert sorted(branches) == ["main", q.PROBE_BASE], branches   # probe branch gone, base kept


RUNNER_IMAGE = "gitea/runner:2.2.0"
JOB_IMAGE = "local/mx-runner:25"
GATE_WORKFLOW = """name: QF gate
on: [pull_request, push]
jobs:
  floor:
    runs-on: qfca-race
    steps:
      - run: sleep 3; exit 1
"""
GATE_CONTEXT = "QF gate / floor (pull_request)"


def _have(image):
    return _docker("image", "inspect", image, check=False).returncode == 0


@pytest.fixture(scope="module")
def racing_canary(tmp_path_factory):
    """Gitea + a REAL act_runner whose workflow fails every PR on the canary, with that context required on main
    (the 12-18 14:12 PR 24 shape: the canary's own gate raced the probe)."""
    if not (_have(RUNNER_IMAGE) and _have(JOB_IMAGE)):
        pytest.skip(f"needs {RUNNER_IMAGE} and {JOB_IMAGE}")
    tag = secrets.token_hex(4)
    net, name, runner = f"qfmc-race-{tag}", f"qfmc-race-g-{tag}", f"qfmc-race-r-{tag}"
    cfg = tmp_path_factory.mktemp("race") / "config.yaml"
    cfg.write_text(f'runner: {{capacity: 2, labels: ["qfca-race:docker://{JOB_IMAGE}"]}}\n'
                   f'container: {{network: "{net}", force_pull: false, valid_volumes: []}}\n')
    _docker("network", "create", net)
    try:
        _docker("run", "-d", "--name", name, "--network", net, "-p", "127.0.0.1::3000",
                "-e", "GITEA__security__INSTALL_LOCK=true", "-e", "GITEA__database__DB_TYPE=sqlite3",
                "-e", f"GITEA__server__ROOT_URL=http://{name}:3000/", IMAGE)
        port = _docker("port", name, "3000/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        url = f"http://127.0.0.1:{port}"
        for _ in range(120):
            try:
                with urllib.request.urlopen(url + "/api/healthz", timeout=2):
                    break
            except (urllib.error.URLError, ConnectionError, OSError):
                time.sleep(0.5)
        password = "Pw-" + secrets.token_hex(12)
        for user, admin in (("bill", True), (q.USER, False)):
            args = ["exec", "-u", "git", name, "gitea", "admin", "user", "create", "--username", user,
                    "--password", password, "--email", f"{user}@example.invalid", "--must-change-password=false"]
            _docker(*(args + (["--admin"] if admin else [])))
        token = _docker("exec", "-u", "git", name, "gitea", "actions", "generate-runner-token").stdout.strip().splitlines()[-1]
        _docker("run", "-d", "--name", runner, "--network", net, "-e", "CONFIG_FILE=/config.yaml",
                "-e", f"GITEA_INSTANCE_URL=http://{name}:3000", "-e", f"GITEA_RUNNER_REGISTRATION_TOKEN={token}",
                "-e", "GITEA_RUNNER_NAME=race", "-v", "/var/run/docker.sock:/var/run/docker.sock",
                "-v", f"{cfg}:/config.yaml:ro", RUNNER_IMAGE)
        for _ in range(60):
            if "declare successfully" in _docker("logs", runner, check=False).stdout + _docker("logs", runner, check=False).stderr:
                break
            time.sleep(1)
        else:
            pytest.fail("runner never declared")
        auth = "Basic " + base64.b64encode(f"bill:{password}".encode()).decode()
        _call(url, auth, "POST", "/orgs", {"username": "qf-canary"})
        repo = "qf-canary/qf-restore-canary"
        _call(url, auth, "POST", "/orgs/qf-canary/repos", {"name": "qf-restore-canary", "auto_init": True,
                                                           "default_branch": "main"})
        _call(url, auth, "POST", f"/repos/{repo}/contents/.gitea/workflows/gate.yml",
              {"branch": "main", "message": "gate", "content": base64.b64encode(GATE_WORKFLOW.encode()).decode()})
        _call(url, auth, "PUT", f"/repos/{repo}/collaborators/{q.USER}", {"permission": "write"})
        _call(url, auth, "POST", f"/repos/{repo}/branch_protections",
              {"rule_name": "main", "enable_status_check": True, "status_check_contexts": [GATE_CONTEXT],
               "protected_file_patterns": ".quality/**;.gitea/workflows/**", "enable_merge_whitelist": True,
               "merge_whitelist_usernames": ["bill", q.USER]})
        merger = "Basic " + base64.b64encode(f"{q.USER}:{password}".encode()).decode()
        mtoken = _call(url, merger, "POST", f"/users/{q.USER}/tokens",
                       {"name": "race", "scopes": ["write:repository", "read:user"]})["sha1"]
        yield url, auth, repo, mtoken
    finally:
        for c in (runner, name):
            _docker("rm", "-f", c, check=False)
        for c in _docker("ps", "-aq", "--filter", f"network={net}", check=False).stdout.split():
            _docker("rm", "-f", c, check=False)   # job containers act_runner left on this test's network only
        _docker("network", "rm", net, check=False)


def test_probe_base_survives_a_racing_real_gate(racing_canary, monkeypatch):
    url, auth, repo, token = racing_canary
    monkeypatch.setattr(q, "URL", url)
    monkeypatch.setattr(q, "CANARY", repo)
    journal = _Journal()
    assert q.probe_base(auth, "apply", journal) is True
    assert q.probe_base(auth, "check") is True
    for filename in (".quality/qfmc-probe", ".gitea/workflows/qfmc-probe.yml"):
        journal = _Journal()
        q.probe(auth, token, filename, journal)   # raises unless refused for the protected file
    # The race was real: the gate workflow ran on the probe heads and reported on them.
    deadline = time.time() + 90
    seen = set()
    while time.time() < deadline and "failure" not in seen:
        for pr in _call(url, auth, "GET", f"/repos/{repo}/pulls?state=all"):
            for s in _call(url, auth, "GET", f"/repos/{repo}/commits/{pr['head']['sha']}/statuses"):
                if s["context"] == GATE_CONTEXT:
                    seen.add(s["status"])
        time.sleep(2)
    assert "failure" in seen, f"the racing gate never reported on a probe head: {seen}"
    pulls = _call(url, auth, "GET", f"/repos/{repo}/pulls?state=all")
    assert pulls and all(p["base"]["ref"] == q.PROBE_BASE and not p["merged"] for p in pulls)
    # rollback keeps the rule, drops qf-merger
    q.probe_base(auth, "rollback")
    rule = _call(url, auth, "GET", f"/repos/{repo}/branch_protections/{q.PROBE_BASE}")
    assert rule["merge_whitelist_usernames"] == ["bill"]


def test_probe_passes_only_on_the_protected_file_refusal(gitea, monkeypatch):
    url, auth, password = gitea
    repo, token = _canary(url, auth, password, "qf-restore-canary", ".quality/**;.gitea/workflows/**")
    monkeypatch.setattr(q, "URL", url)
    monkeypatch.setattr(q, "CANARY", repo)
    assert q.probe_base(auth, "apply", _Journal()) is True
    for filename in (".quality/qfmc-probe", ".gitea/workflows/qfmc-probe.yml"):
        journal = _Journal()
        q.probe(auth, token, filename, journal)   # raises ApplyError unless Gitea refused for the protected file
        _closed_and_deleted(url, auth, repo, journal)


def test_probe_fails_when_the_file_is_not_protected(gitea, monkeypatch):
    # Posting the required statuses must never turn a missing protected_file_patterns into a pass: the merge goes
    # through, and probe() says so.
    url, auth, password = gitea
    repo, token = _canary(url, auth, password, "unprotected-canary", "")
    monkeypatch.setattr(q, "URL", url)
    monkeypatch.setattr(q, "CANARY", repo)
    with pytest.raises(q.ApplyError, match="no protected_file_patterns"):
        q.probe_base(auth, "apply", _Journal())   # apply refuses a canary without protected files
    # Build the base by hand without patterns: the probe must then merge and say so, never pass.
    _call(url, auth, "POST", f"/repos/{repo}/branches", {"old_branch_name": "main", "new_branch_name": q.PROBE_BASE})
    _call(url, auth, "POST", f"/repos/{repo}/branch_protections",
          {"rule_name": q.PROBE_BASE, "enable_merge_whitelist": True, "merge_whitelist_usernames": ["bill", q.USER]})
    with pytest.raises((RuntimeError, q.ApplyError)):
        q.probe(auth, token, ".quality/qfmc-probe", _Journal())
    pulls = _call(url, auth, "GET", f"/repos/{repo}/pulls?state=all")
    assert any(p["merged"] for p in pulls), "the unprotected probe should have merged in the throwaway repo"


# ---- 12-19 option (a): apply no longer probes; `probe` records a pass, `enable-timer` needs a matching one ----

def _local_sudo(calls):
    """Run qfmc's sudo commands as this user on a temp state dir (no chown); systemctl is only recorded."""
    def sudo(*args, data=None, optional=False):
        calls.append(args)
        if args[0] == "systemctl":
            return subprocess.CompletedProcess(args, 0, b"", b"")
        argv = list(args)
        for flag in ("-o", "-g"):
            while argv[0] == "install" and flag in argv:
                del argv[argv.index(flag):argv.index(flag) + 2]
        result = subprocess.run(argv, input=data, capture_output=True)
        if result.returncode and not optional:
            raise subprocess.CalledProcessError(result.returncode, argv)
        return result
    return sudo


def test_probe_mode_then_enable_timer_on_real_gitea(gitea, monkeypatch, tmp_path):
    url, auth, password = gitea
    repo, token = _canary(url, auth, password, "probe-mode-canary", ".quality/**;.gitea/workflows/**")
    state = tmp_path / "merge"
    state.mkdir()
    for name, value in (("URL", url), ("CANARY", repo), ("STATE", str(state)),
                        ("PENDING", str(state) + "-inventory.json"), ("INVENTORY", str(state / "inventory.json"))):
        monkeypatch.setattr(q, name, value)
    calls = []
    monkeypatch.setattr(q, "sudo", _local_sudo(calls))
    monkeypatch.setattr(q, "check_host", lambda: True)   # stat/is-active of the real host are not under test
    assert q.probe_base(auth, "apply", _Journal()) is True
    # What apply leaves behind: the installed token and qf_merge.py, and the inventory naming the token.
    (state / "token").write_text(token)
    (state / q.TOKEN_ID).write_text("8")   # an older install's id: probe must refuse before touching Gitea
    (state / "qf_merge.py").write_bytes(b"# installed\n")
    (state / "inventory.json").write_text(json.dumps(
        {"repos": [], "canary": repo, "tokens": ["probe-x"], "latest_token": {"name": "probe-x", "id": 7}}))

    with pytest.raises(q.ApplyError, match="no probe pass recorded"):
        q.enable_timer(q.Journal())
    with pytest.raises(q.ApplyError, match="installed token is not the latest"):
        q.run_probe(auth, q.Journal())
    assert _call(url, auth, "GET", f"/repos/{repo}/pulls?state=all") == []
    (state / q.TOKEN_ID).write_text("7")
    assert q.run_probe(auth, q.Journal()) == 0   # the real protected-file refusal, twice
    proof_text = (state / q.PROOF).read_text()
    assert json.loads(proof_text)["token_id"] == 7 and token not in proof_text
    _closed_and_deleted(url, auth, repo, SimpleNamespace(
        inventory=json.loads((state / "inventory.json").read_text())))

    (state / "qf_merge.py").write_bytes(b"# changed after the probe\n")
    with pytest.raises(q.ApplyError, match="qf_merge.py changed since the probe"):
        q.enable_timer(q.Journal())
    assert not any(c[:2] == ("systemctl", "enable") for c in calls)
    (state / "qf_merge.py").write_bytes(b"# installed\n")
    assert q.enable_timer(q.Journal()) == 0
    assert ("systemctl", "enable", "--now", q.UNITS[0]) in calls
