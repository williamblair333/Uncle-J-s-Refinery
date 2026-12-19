"""break_glass.py against the REAL Gitea image the live server runs: the merge is pinned to the head it read.

12-18 review of approval-watch: break_glass.py read the PR head, relaxed protection, then merged whatever the head was
by then; a push in that gap merged a commit nobody approved. Now the merge sends head_commit_id, and Gitea 28.4.0
answers a stale one with 409 "head out of date" and merges nothing. Here a real push lands at the moment protection
is relaxed (between the head read and the merge), on a throwaway container of the same image.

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
sys.path.insert(0, str(ROOT / "docs" / "quality-framework"))
import break_glass  # noqa: E402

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
def gitea(tmp_path_factory):
    name = "qfbg-real-" + secrets.token_hex(4)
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
        for user, admin in (("bill", True), ("wk", False)):
            args = ["exec", "-u", "git", name, "gitea", "admin", "user", "create", "--username", user,
                    "--password", password, "--email", f"{user}@example.invalid", "--must-change-password=false"]
            _docker(*(args + (["--admin"] if admin else [])))
        bill = "Basic " + base64.b64encode(f"bill:{password}".encode()).decode()
        wk = "Basic " + base64.b64encode(f"wk:{password}".encode()).decode()
        _call(url, bill, "POST", "/user/repos", {"name": "r", "auto_init": True, "default_branch": "main"})
        _call(url, bill, "PUT", "/repos/bill/r/collaborators/wk", {"permission": "write"})
        _call(url, bill, "POST", "/repos/bill/r/branch_protections",
              {"rule_name": "main", "protected_file_patterns": "protected/*", "enable_merge_whitelist": True,
               "merge_whitelist_usernames": ["bill"]})
        token = _call(url, bill, "POST", "/users/bill/tokens",
                      {"name": "bg-" + secrets.token_hex(3), "scopes": ["write:repository", "read:user"]})["sha1"]
        home = tmp_path_factory.mktemp("home")
        (home / "creds").write_text(f"http://bill:{token}@127.0.0.1:{port}\n")
        (home / ".gitconfig").write_text(f"[credential]\n\thelper = store --file={home / 'creds'}\n")
        yield {"url": url, "bill": bill, "wk": wk, "home": home}
    finally:
        _docker("rm", "-f", name, check=False)


def _pr(g, branch):
    _call(g["url"], g["wk"], "POST", "/repos/bill/r/contents/protected/" + branch,
          {"content": base64.b64encode(branch.encode()).decode(), "new_branch": branch, "message": branch})
    pr = _call(g["url"], g["wk"], "POST", "/repos/bill/r/pulls", {"head": branch, "base": "main", "title": branch})
    return pr["number"], pr["head"]["sha"]


def _push(g, branch):
    _call(g["url"], g["wk"], "POST", "/repos/bill/r/contents/late-" + branch,
          {"content": base64.b64encode(b"late").decode(), "branch": branch, "message": "late push"})


@pytest.fixture
def run(gitea, monkeypatch):
    monkeypatch.setenv("GITEA_URL", gitea["url"])
    monkeypatch.setenv("HOME", str(gitea["home"]))
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    for key in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GITEA_TOKEN", "QF_SCOPED_REQUIRED"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(Path, "home", lambda: gitea["home"])
    return lambda *argv: break_glass.main(list(argv))


def _merged(g, pr):
    return _call(g["url"], g["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"]


def _rule(g):
    return _call(g["url"], g["bill"], "GET", "/repos/bill/r/branch_protections/main")


def test_a_push_between_the_head_read_and_the_merge_is_not_merged(gitea, run, monkeypatch, capsys):
    pr, _ = _pr(gitea, "race")
    real_api = break_glass.api
    merges = []

    def api(method, path, body=None):
        if method == "POST" and path.endswith("/merge"):
            merges.append(body)
        result = real_api(method, path, body)
        if method == "PATCH" and body and body.get("protected_file_patterns") == "":
            _push(gitea, "race")   # lands after the head was read, before the merge
            time.sleep(1)
        return result

    monkeypatch.setattr(break_glass, "api", api)
    assert run("bill/r", str(pr), "race test") == 1
    # The refusal is Gitea's head pin (409 "head out of date"), not some other merge refusal.
    assert "the PR head moved" in capsys.readouterr().err
    log = Path(gitea["home"]) / ".local/state/quality-framework/break-glass.log"
    last = json.loads(log.read_text().splitlines()[-1])
    assert last["merge_result"]["last_http_code"] == 409
    assert _merged(gitea, pr) is False
    assert len(merges) == 1 and merges[0]["head_commit_id"]
    assert _rule(gitea)["protected_file_patterns"] == "protected/*"


def test_head_other_than_the_approved_one_changes_nothing(gitea, run):
    pr, head = _pr(gitea, "stale")
    _push(gitea, "stale")
    time.sleep(1)
    assert run("bill/r", str(pr), "stale test", "--head", head) == 2
    assert _merged(gitea, pr) is False
    statuses = _call(gitea["url"], gitea["bill"], "GET",
                     f"/repos/bill/r/commits/{_call(gitea['url'], gitea['bill'], 'GET', f'/repos/bill/r/pulls/{pr}')['head']['sha']}/statuses")
    assert not [s for s in statuses if s["context"] == "break-glass"]
    assert _rule(gitea)["protected_file_patterns"] == "protected/*"


def test_the_approved_head_merges_and_protection_is_restored(gitea, run):
    pr, head = _pr(gitea, "ok")
    assert run("bill/r", str(pr), "ok test", "--head", head) == 0
    assert _merged(gitea, pr) is True
    assert _rule(gitea)["protected_file_patterns"] == "protected/*"
