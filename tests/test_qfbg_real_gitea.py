"""qfbg against the REAL Gitea image the live server runs (12-19).

The full own-login break-glass: a stale qf-bg-* token from a killed run is deleted, a fresh one is minted from bill's
password, break_glass.py (loaded from pinned bytes, unchanged) merges a PR that changes a protected file, protection
is restored, and the token is gone (GET /user with it answers 401), also when break_glass refuses. 2FA is off in the
throwaway container; test_qfbg.py covers the one-code-per-request TOTP path with a fake.

Skips when docker or the image is missing (CI job containers have no docker): run it locally.
"""
import base64
import json
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "qf_bg"))
import make_qfbg  # noqa: E402
import qfbg  # noqa: E402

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
    name = "qfbg-own-" + secrets.token_hex(4)
    _docker("run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::3000",
            "-e", "GITEA__security__INSTALL_LOCK=true", "-e", "GITEA__database__DB_TYPE=sqlite3",
            "-e", "GITEA__service__DISABLE_REGISTRATION=true", IMAGE)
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
        for user, admin in (("bill", True), ("agent-bot", False)):
            args = ["exec", "-u", "git", name, "gitea", "admin", "user", "create", "--username", user,
                    "--password", password, "--email", f"{user}@example.invalid", "--must-change-password=false"]
            _docker(*(args + (["--admin"] if admin else [])))
        bill = "Basic " + base64.b64encode(f"bill:{password}".encode()).decode()
        bot = "Basic " + base64.b64encode(f"agent-bot:{password}".encode()).decode()
        _call(url, bill, "POST", "/user/repos", {"name": "r", "auto_init": True, "default_branch": "main"})
        _call(url, bill, "PUT", "/repos/bill/r/collaborators/agent-bot", {"permission": "write"})
        _call(url, bill, "POST", "/repos/bill/r/branch_protections",
              {"rule_name": "main", "protected_file_patterns": ".quality/**", "enable_merge_whitelist": True,
               "merge_whitelist_usernames": ["bill"], "required_approvals": 1,
               "enable_approvals_whitelist": True, "approvals_whitelist_username": ["bill"]})
        yield {"url": url, "bill": bill, "bot": bot, "password": password}
    finally:
        _docker("rm", "-f", name, check=False)


def _pr(g, branch):
    _call(g["url"], g["bot"], "POST", "/repos/bill/r/contents/.quality/" + branch,
          {"content": base64.b64encode(branch.encode()).decode(), "new_branch": branch, "message": branch})
    pr = _call(g["url"], g["bot"], "POST", "/repos/bill/r/pulls", {"head": branch, "base": "main", "title": branch})
    return pr["number"], pr["head"]["sha"]


def _tokens(g):
    return [t["name"] for t in _call(g["url"], g["bill"], "GET", "/users/bill/tokens?limit=50")]


def _rule(g):
    return _call(g["url"], g["bill"], "GET", "/repos/bill/r/branch_protections/main")


class Tty:
    def __init__(self, lines):
        self.lines = lines
        self.text = []

    def write(self, text):
        self.text.append(text)
        return len(text)

    def flush(self):
        pass

    def readline(self):
        return self.lines.pop(0) + "\n" if self.lines else ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def run(gitea, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")   # no stored credential anywhere: only the minted token
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GITEA_TOKEN", raising=False)
    monkeypatch.delenv("GITEA_URL", raising=False)
    pinned = {rel: (ROOT / rel).read_bytes() for rel in make_qfbg.MANIFEST_FILES}
    q = qfbg.load("qfmc_real", qfbg.QFMC, pinned, ROOT)
    bg = qfbg.load("break_glass_real", qfbg.BREAK_GLASS, pinned, ROOT)
    monkeypatch.setattr(q, "URL", gitea["url"])
    monkeypatch.setattr(qfbg, "no_dump", lambda: None)   # dumpable off would stop pytest's own tooling; unit-tested
    lines = []
    monkeypatch.setattr(q, "open_tty", lambda path="/dev/tty": Tty(lines))
    monkeypatch.setattr(qfbg.getpass, "getpass", lambda prompt, stream: stream.readline().rstrip("\n"))

    def go(*argv):
        lines[:] = [gitea["password"], ""]   # password; Enter = 2FA off
        return qfbg.run(qfbg.parse(list(argv)), q, bg)
    return go


def test_own_login_merges_a_protected_file_pr_and_leaves_no_token(gitea, run, capsys):
    _call(gitea["url"], gitea["bill"], "POST", "/users/bill/tokens",
          {"name": "qf-bg-20261219000000000000", "scopes": ["read:user"]})   # what a SIGKILLed run leaves
    before = _rule(gitea)
    pr, head = _pr(gitea, "tier")
    # break_glass relaxes checks and protected files, never approvals: without William's Approve it is not merged.
    assert run("bill/r", str(pr), "--head", head) == 1
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is False
    # agent-bot authored it, so William can Approve (no 422); then his own-login run merges it.
    _call(gitea["url"], gitea["bill"], "POST", f"/repos/bill/r/pulls/{pr}/reviews",
          {"event": "APPROVED", "body": "ok", "commit_id": head})
    assert run("bill/r", str(pr), "--head", head) == 0
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is True
    after = _rule(gitea)
    for key in ("protected_file_patterns", "merge_whitelist_usernames", "required_approvals",
                "approvals_whitelist_username", "enable_merge_whitelist"):
        assert after[key] == before[key], key
    assert not [t for t in _tokens(gitea) if t.startswith("qf-bg-")], _tokens(gitea)
    out = capsys.readouterr().out
    assert "deleted stale token qf-bg-20261219000000000000" in out
    assert "GET /user with it answers 401" in out
    assert gitea["password"] not in out


def test_token_is_deleted_when_break_glass_refuses(gitea, run, capsys):
    pr, head = _pr(gitea, "stale-head")
    assert run("bill/r", str(pr), "--head", "0" * 40) == 2   # not the PR head: break_glass refuses
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is False
    assert not [t for t in _tokens(gitea) if t.startswith("qf-bg-")]
    assert "GET /user with it answers 401" in capsys.readouterr().out
