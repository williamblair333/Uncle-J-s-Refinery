"""2A against a REAL Gitea 28.4.0: a repo whose main rule requires no status checks.
qf_merge.run() must skip a head with a pending status, skip a status-less head inside the quiet period,
and merge a head whose statuses are all success."""
import base64
import json
import secrets
import shutil
import subprocess
import time
import urllib.error
import urllib.request

import pytest

from scripts.qf_merge import qf_merge as m
from tests.test_regent import Key, regent

IMAGE = "docker.gitea.com/gitea:28.4.0"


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
    name = "qf-merge-2a-" + secrets.token_hex(4)
    _docker("run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::3000",
            "-e", "GITEA__security__INSTALL_LOCK=true", "-e", "GITEA__database__DB_TYPE=sqlite3", IMAGE)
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
        for user, admin in (("bill", True), ("qf-merger", False)):
            args = ["exec", "-u", "git", name, "gitea", "admin", "user", "create", "--username", user,
                    "--password", password, "--email", f"{user}@example.invalid", "--must-change-password=false"]
            _docker(*(args + (["--admin"] if admin else [])))
        auth = "Basic " + base64.b64encode(f"bill:{password}".encode()).decode()
        _call(url, auth, "POST", "/user/repos", {"name": "demo", "auto_init": True, "default_branch": "main"})
        _call(url, auth, "PUT", "/repos/bill/demo/collaborators/qf-merger", {"permission": "write"})
        _call(url, auth, "POST", "/repos/bill/demo/contents/.quality/tier",
              {"branch": "main", "message": "tier", "content": base64.b64encode(b"tier: tool\n").decode()})
        # A governed repo with no required gate: main protected, merge allowlist, no status checks.
        _call(url, auth, "POST", "/repos/bill/demo/branch_protections",
              {"rule_name": "main", "enable_merge_whitelist": True,
               "merge_whitelist_usernames": ["bill", "qf-merger"], "enable_status_check": False})
        merger = "Basic " + base64.b64encode(f"qf-merger:{password}".encode()).decode()
        token = _call(url, merger, "POST", "/users/qf-merger/tokens",
                      {"name": "m", "scopes": ["write:repository", "read:user"]})["sha1"]
        yield url, auth, token
    finally:
        _docker("rm", "-f", name, check=False)


def _pr(url, auth, branch, status=None):
    _call(url, auth, "POST", "/repos/bill/demo/branches", {"old_branch_name": "main", "new_branch_name": branch})
    _call(url, auth, "POST", f"/repos/bill/demo/contents/{branch}.txt",
          {"branch": branch, "message": branch, "content": base64.b64encode(b"x\n").decode()})
    pr = _call(url, auth, "POST", "/repos/bill/demo/pulls", {"title": branch, "base": "main", "head": branch})
    if status:
        _call(url, auth, "POST", f"/repos/bill/demo/statuses/{pr['head']['sha']}",
              {"state": status, "context": "ci / test (pull_request)"})
    for _ in range(30):   # wait until Gitea has computed mergeability
        if _call(url, auth, "GET", f"/repos/bill/demo/pulls/{pr['number']}").get("mergeable"):
            break
        time.sleep(1)
    return pr["number"]


def _run(url, token, monkeypatch, tmp_path):
    monkeypatch.setattr(m, "URL", url)
    monkeypatch.setattr(m, "STATE", tmp_path)
    lines = []
    assert m.run(token, ["bill/demo"], {}, lines.append) == 0
    return lines


def _merged(url, auth, number):
    return _call(url, auth, "GET", f"/repos/bill/demo/pulls/{number}")["merged"]


def test_empty_required_set_on_real_gitea(gitea, monkeypatch, tmp_path):
    url, auth, token = gitea
    pending = _pr(url, auth, "pending", "pending")
    fresh = _pr(url, auth, "fresh")
    lines = _run(url, token, monkeypatch, tmp_path)
    assert any(f"#{pending} " in line and "skip no required gates: ci / test (pull_request) pending" in line
               for line in lines), lines
    assert any(f"#{fresh} " in line and "skip no required gates: quiet period" in line for line in lines), lines
    assert not _merged(url, auth, pending) and not _merged(url, auth, fresh)

    # The quiet period is measured from Gitea's own updated_at: shrink it to prove a status-less head then merges.
    monkeypatch.setattr(m, "QUIET_MINUTES", 0)
    _run(url, token, monkeypatch, tmp_path)
    assert _merged(url, auth, fresh)
    assert not _merged(url, auth, pending)

    green = _pr(url, auth, "green", "success")
    monkeypatch.setattr(m, "QUIET_MINUTES", 15)
    lines = _run(url, token, monkeypatch, tmp_path)
    assert any(f"#{green} " in line and "merged gates passed" in line for line in lines), lines
    assert _merged(url, auth, green)
    assert not _merged(url, auth, pending)


def test_push_moves_pr_updated_at_on_real_gitea(gitea):
    # The quiet period counts from PR updated_at: a new push to an old PR must move it, or a fresh head with no
    # status yet would merge at once.
    url, auth, _ = gitea
    number = _pr(url, auth, "late")
    before = _call(url, auth, "GET", f"/repos/bill/demo/pulls/{number}")["updated_at"]
    time.sleep(2)
    _call(url, auth, "POST", "/repos/bill/demo/contents/late-2.txt",
          {"branch": "late", "message": "second push", "content": base64.b64encode(b"y\n").decode()})
    after = before
    for _ in range(20):
        after = _call(url, auth, "GET", f"/repos/bill/demo/pulls/{number}")["updated_at"]
        if after != before:
            break
        time.sleep(1)
    assert after > before, (before, after)


def test_a_signed_review_comment_approves_on_real_gitea(gitea, monkeypatch, tmp_path):
    """The bot's token has no issue scope, so the signature must arrive with the reviews. Anyone may post it, also the
    PR's own author, and Gitea has to give the text back byte for byte or the signature breaks."""
    url, auth, token = gitea
    root = "/repos/bill/keyed"
    _call(url, auth, "POST", "/user/repos", {"name": "keyed", "auto_init": True, "default_branch": "main"})
    _call(url, auth, "PUT", root + "/collaborators/qf-merger", {"permission": "write"})
    _call(url, auth, "POST", root + "/branch_protections", {"rule_name": "main", "enable_status_check": False})
    _call(url, auth, "POST", root + "/branches", {"old_branch_name": "main", "new_branch_name": "change"})
    _call(url, auth, "POST", root + "/contents/x.txt",
          {"branch": "change", "message": "x", "content": base64.b64encode(b"x\n").decode()})
    pr = _call(url, auth, "POST", root + "/pulls", {"title": "x", "base": "main", "head": "change"})
    number, head = pr["number"], pr["head"]["sha"]
    _call(url, auth, "POST", root + f"/statuses/{head}", {"state": "success", "context": "ci / test"})
    for _ in range(30):
        if _call(url, auth, "GET", root + f"/pulls/{number}").get("mergeable"):
            break
        time.sleep(1)
    key, sent = Key(), []
    (tmp_path / "regent.allowed_signers").write_text(key.line())
    monkeypatch.setattr(m, "URL", url)
    monkeypatch.setattr(m, "STATE", tmp_path)
    monkeypatch.setattr(m, "telegram", sent.append)

    def run():
        lines = []
        assert m.run(token, ["bill/keyed"], {}, lines.append) == 0
        return " / ".join(lines)

    assert "skip bill approval required" in run()
    now = int(time.time())
    text = regent.statement("bill/keyed", number, head, "main", now, now + 3600)
    _call(url, auth, "POST", root + f"/pulls/{number}/reviews", {"event": "COMMENT", "body": text + key.sign(text)})
    assert "approved by key, waiting" in run() and len(sent) == 1
    path = tmp_path / "regent-pending.json"
    rows = json.loads(path.read_text())
    rows[f"bill/keyed#{number}"]["since"] -= 120
    path.write_text(json.dumps(rows))
    assert "approved by key, signature" in run()
    assert _call(url, auth, "GET", root + f"/pulls/{number}")["merged"]


@pytest.mark.parametrize("branch", ["trunk", "release/v4"])
def test_default_branch_with_another_name_on_real_gitea(gitea, monkeypatch, tmp_path, branch):
    """q172: protection, tier and merge work on the default branch, whatever it's called, but only once qfmc has set
    it up. This rule has no merge whitelist, so real Gitea alone would let qf-merger merge."""
    url, auth, token = gitea
    name = "other-" + branch.replace("/", "-")
    root = f"/repos/bill/{name}"
    _call(url, auth, "POST", "/user/repos", {"name": name, "auto_init": True, "default_branch": branch})
    _call(url, auth, "PUT", root + "/collaborators/qf-merger", {"permission": "write"})
    _call(url, auth, "POST", root + "/contents/.quality/tier",
          {"branch": branch, "message": "tier", "content": base64.b64encode(b"tier: tool\n").decode()})
    _call(url, auth, "POST", root + "/branches", {"old_branch_name": branch, "new_branch_name": "change"})
    _call(url, auth, "POST", root + "/contents/x.txt",
          {"branch": "change", "message": "x", "content": base64.b64encode(b"x\n").decode()})
    pr = _call(url, auth, "POST", root + "/pulls", {"title": "x", "base": branch, "head": "change"})
    _call(url, auth, "POST", root + f"/statuses/{pr['head']['sha']}", {"state": "success", "context": "ci / test"})
    monkeypatch.setattr(m, "URL", url)
    monkeypatch.setattr(m, "STATE", tmp_path)

    def wait_mergeable():
        for _ in range(30):
            if _call(url, auth, "GET", root + f"/pulls/{pr['number']}").get("mergeable"):
                return
            time.sleep(1)
        raise AssertionError("Gitea never called the PR mergeable")

    def run(branches):
        lines = []
        assert m.run(token, ["bill/" + name], {}, lines.append, branches) == 0, lines
        return "\n".join(lines), _call(url, auth, "GET", root + f"/pulls/{pr['number']}")["merged"]

    wait_mergeable()
    log, merged = run({"bill/" + name: branch})
    assert f"skip no {branch} protection" in log and not merged
    _call(url, auth, "POST", root + "/branch_protections", {"rule_name": branch, "enable_status_check": False})
    log, merged = run({})
    assert f"skip default branch {branch} not set up by qfmc" in log and not merged
    wait_mergeable()     # Gitea checks open PRs again after a protection change; the bot skips them until then
    log, merged = run({"bill/" + name: branch})
    assert "tool merged gates passed" in log and merged
