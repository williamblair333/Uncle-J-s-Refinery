"""qfbg against the REAL Gitea image the live server runs (12-19), with a WebAuthn key enrolled for bill as on the live
server: basic auth for bill is refused, and the run signs in through the browser (oauth_login.py).

The "browser" here already holds a signed-in Gitea session (as William's does; a WebAuthn sign-in can't be scripted),
approves the public app qf-cli and follows the redirect to the loopback listener. break_glass.py (pinned bytes,
unchanged) then merges a PR that changes a protected file with the OAuth access token in its own "token <x>" header,
protection is restored, and bill has no access token afterwards (none is minted). Also on a real pty through the
built ~/qfbg. Skips when docker or the image is missing (CI job containers have no docker): run it locally.
"""
import base64
import html
import http.cookiejar
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "qf_bg"))
sys.path.insert(0, str(ROOT / "scripts" / "qf_merge"))
import make_qfbg  # noqa: E402
import oauth_login as ol  # noqa: E402
import qfbg  # noqa: E402

IMAGE = "docker.gitea.com/gitea:28.5.0"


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _req(opener, url, data=None, origin=None):
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    head = {"Origin": origin, "Sec-Fetch-Site": "same-origin"} if origin else {}
    if body:
        head["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        with opener.open(urllib.request.Request(url, data=body, headers=head), timeout=20) as r:
            return r.status, r.headers, r.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers, exc.read().decode(errors="replace")


def _signed_in_browser(url, password):
    """A browser with a live Gitea session for bill, made before the key is enrolled. Returns open(authorize_url)."""
    web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), _NoRedirect)
    status, _, _ = _req(web, url + "/user/login", {"user_name": "bill", "password": password}, url)
    assert status == 303, status
    seen = []

    def visit(authorize):
        try:
            status, headers, page = _req(web, authorize)
            if status == 200:   # the consent page
                fields = {k: html.unescape(v) for k, v in
                          re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page)}
                status, headers, _ = _req(web, url + "/login/oauth/grant", dict(fields, granted="true"), url)
            seen.append(_req(urllib.request.build_opener(_NoRedirect), headers["Location"])[0])
        except Exception as exc:   # surfaces in the test through `seen`, never hangs it
            seen.append(repr(exc))

    def start(authorize):
        threading.Thread(target=visit, args=(authorize,), daemon=True).start()
    start.seen = seen
    return start


def _bill_tokens(g):
    """bill's access tokens, read from the database: the token API needs basic auth, which WebAuthn refuses."""
    out = _docker("exec", "-u", "git", g["name"], "sqlite3", "-cmd", ".timeout 15000", "/data/gitea/gitea.db",
                  "SELECT count(*) FROM access_token WHERE uid = 1", check=False)
    assert out.returncode == 0, out.stderr
    return int(out.stdout.strip())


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
        basic = "Basic " + base64.b64encode(f"bill:{password}".encode()).decode()
        bot = "Basic " + base64.b64encode(f"agent-bot:{password}".encode()).decode()
        _call(url, basic, "POST", "/user/repos", {"name": "r", "auto_init": True, "default_branch": "main"})
        _call(url, basic, "PUT", "/repos/bill/r/collaborators/agent-bot", {"permission": "write"})
        _call(url, basic, "POST", "/repos/bill/r/branch_protections",
              {"rule_name": "main", "protected_file_patterns": ".quality/**", "enable_merge_whitelist": True,
               "merge_whitelist_usernames": ["bill"], "required_approvals": 1,
               "enable_approvals_whitelist": True, "approvals_whitelist_username": ["bill"]})
        cid = _call(url, basic, "POST", "/user/applications/oauth2",
                    {"name": "qf-cli", "redirect_uris": ["http://127.0.0.1/callback"],
                     "confidential_client": False})["client_id"]
        browser = _signed_in_browser(url, password)
        # The test's own bill access (to Approve and read back), through the same sign-in the tool uses.
        bearer = ol.bearer(ol.login(url, cid, out=lambda *_: None, timeout=60, open_browser=False, on_url=browser))
        # William's keys: from here on Gitea refuses basic auth for bill, as on the live server since 12-19.
        _docker("exec", "-u", "git", name, "sqlite3", "-cmd", ".timeout 15000", "/data/gitea/gitea.db",
                "INSERT INTO webauthn_credential (name, lower_name, user_id, credential_id, public_key, "
                "attestation_type, aaguid, sign_count, clone_warning, created_unix, updated_unix) "
                "VALUES ('key','key',1,X'0102',X'0304','none',X'00',0,0,0,0)")
        try:
            _call(url, basic, "GET", "/user")
            pytest.fail("basic auth still accepted after the WebAuthn enrol")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
        yield {"url": url, "bill": bearer, "bot": bot, "password": password, "name": name, "cid": cid,
               "browser": browser}
    finally:
        _docker("rm", "-f", name, check=False)


def _pr(g, branch):
    _call(g["url"], g["bot"], "POST", "/repos/bill/r/contents/.quality/" + branch,
          {"content": base64.b64encode(branch.encode()).decode(), "new_branch": branch, "message": branch})
    pr = _call(g["url"], g["bot"], "POST", "/repos/bill/r/pulls", {"head": branch, "base": "main", "title": branch})
    return pr["number"], pr["head"]["sha"]


def _rule(g):
    return _call(g["url"], g["bill"], "GET", "/repos/bill/r/branch_protections/main")


@pytest.fixture
def run(gitea, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")   # no stored credential anywhere: only the sign-in's token
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GITEA_TOKEN", raising=False)
    monkeypatch.delenv("GITEA_URL", raising=False)
    pinned = {rel: (ROOT / rel).read_bytes() for rel in make_qfbg.MANIFEST_FILES}
    q = qfbg.load("qfmc_real", qfbg.QFMC, pinned, ROOT)
    q.use_pinned(pinned, ROOT)
    bg = qfbg.load("break_glass_real", qfbg.BREAK_GLASS, pinned, ROOT)
    monkeypatch.setattr(q, "URL", gitea["url"])
    monkeypatch.setattr(qfbg, "no_dump", lambda: None)   # dumpable off would stop pytest's own tooling; unit-tested
    real = q._oauth["module"]
    q._oauth.update(client_id=gitea["cid"], module=types.SimpleNamespace(
        bearer=real.bearer, login=lambda url, cid, out=print: real.login(
            url, cid, out=out, timeout=60, open_browser=False, on_url=gitea["browser"])))

    def go(*argv):
        return qfbg.run(qfbg.parse(list(argv)), q, bg)
    return go


def test_own_login_merges_a_protected_file_pr_and_leaves_no_token(gitea, run, capsys):
    before = _rule(gitea)
    tokens = _bill_tokens(gitea)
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
    assert _bill_tokens(gitea) == tokens == 0, "no access token minted"
    captured = capsys.readouterr()
    out = captured.out + captured.err   # break_glass reports on stderr
    assert "RESTORED OK" in out and "Sign in to Gitea in your browser" in out
    assert gitea["password"] not in out and gitea["bill"].split(" ", 1)[1] not in out


def test_break_glass_refusing_a_wrong_head_changes_nothing(gitea, run):
    before = _rule(gitea)
    pr, head = _pr(gitea, "stale-head")
    assert run("bill/r", str(pr), "--head", "0" * 40) == 2   # not the PR head: break_glass refuses
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is False
    assert _rule(gitea)["protected_file_patterns"] == before["protected_file_patterns"]
    assert _bill_tokens(gitea) == 0


def test_the_built_wrapper_on_a_real_terminal(gitea, tmp_path):
    """The real interface William uses: make_qfbg renders ~/qfbg from a clean checkout, bash runs it on a real pty,
    the browser signs in when the URL appears, and it merges against real Gitea with the key enrolled. Only qfmc's
    URL and the client_id differ (the container), so the pinned bytes are what this test commits."""
    import pty
    import select
    repo = tmp_path / "repo"
    for rel in make_qfbg.MANIFEST_FILES + (make_qfbg.TEMPLATE,):
        dest = repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = (ROOT / rel).read_bytes()
        if rel == "scripts/qf_merge/qfmc.py":
            data = data.replace(b'URL = "https://gitea.home.arpa"', f'URL = "{gitea["url"]}"'.encode(), 1)
        if rel == "config/qf-oauth-client.txt":
            data = gitea["cid"].encode() + b"\n"
        dest.write_bytes(data)
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "b"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    text = make_qfbg.render(repo)
    user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    text = text.replace("[[ $(/usr/bin/id -un) == bill ]] || exit 1", f"[[ $(/usr/bin/id -un) == {user} ]] || exit 1",
                        1)
    text = text.replace("log=/home/bill/.local/state/quality-framework/william-run.log", f"log={tmp_path}/run.log", 1)
    if user != "bill":   # qfbg.py itself refuses any local user but bill
        pytest.skip("qfbg runs only as Unix user bill")
    wrapper = tmp_path / "qfbg"
    wrapper.write_text(text)
    pr, head = _pr(gitea, "via-pty")
    _call(gitea["url"], gitea["bill"], "POST", f"/repos/bill/r/pulls/{pr}/reviews",
          {"event": "APPROVED", "body": "ok", "commit_id": head})
    # No DISPLAY, and BROWSER=/bin/true: xdg-open (if installed) opens nothing on the desktop of whoever runs this.
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "LANG": "C.UTF-8", "BROWSER": "/bin/true"}
    # From a shell that stays open, as William runs it. The wrapper's last line goes through a background tee: started
    # directly, the terminal closes with the wrapper and kills tee first (2026-12-26: a stand-in script lost it in 382 of 400).
    shell = ('bash "$@"; rc=$?; for _ in {1..100}; do grep -q "=== DONE" "$0" && break; sleep 0.1; done; exit $rc')
    pid, fd = pty.fork()
    if pid == 0:
        os.execve("/bin/bash", ["bash", "-c", shell, f"{tmp_path}/run.log", str(wrapper), "bill/r", str(pr),
                                "--head", head], env)
    seen, signed = b"", False
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if select.select([fd], [], [], 0.5)[0]:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            seen += chunk
        found = re.search(rb"(http://127\.0\.0\.1:\d+/login/oauth/authorize\?\S+)", seen)
        if found and not signed:
            signed = True
            gitea["browser"](found.group(1).decode())
    _, status = os.waitpid(pid, 0)
    out = seen.decode(errors="replace")
    assert os.WEXITSTATUS(status) == 0, out
    assert "=== DONE QFBG rc=0 (ok)" in out and "RESTORED OK" in out, out
    assert "URL yourself" in out, out   # printed whether or not xdg-open exists
    assert "password" not in out.lower().split("=== start qfbg", 1)[1], "no password prompt any more"
    assert _call(gitea["url"], gitea["bill"], "GET", f"/repos/bill/r/pulls/{pr}")["merged"] is True
    assert _bill_tokens(gitea) == 0
