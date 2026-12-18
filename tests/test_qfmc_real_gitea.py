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
        yield url, auth
    finally:
        _docker("rm", "-f", name, check=False)


@pytest.mark.parametrize("repo,approvals", [
    (REPO, (0, False, [])),
    (APPROVED, (1, True, ["bill"])),
])
def test_apply_adds_merger_and_leaves_approvals_on_real_gitea(gitea, monkeypatch, repo, approvals):
    url, auth = gitea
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
