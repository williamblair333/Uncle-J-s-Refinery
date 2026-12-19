"""oauth_login against the REAL Gitea 28.4.0 image (12-19, WebAuthn on bill's account broke every basic-auth login).

A headless "browser" (cookie session) signs in, approves the public app on Gitea's consent page and follows the redirect
to the loopback listener, as William's browser will. Then a WebAuthn credential is enrolled for bill (sqlite, no API):
basic auth is refused with Gitea's own message, and the Bearer token still does what qfmc/qfbg/qfx3 need, a PR merge
included. Skips when docker or the image is missing.
"""
import base64
import html
import http.cookiejar
import json
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "qf_merge"))
import oauth_login as ol  # noqa: E402

IMAGE = "docker.gitea.com/gitea:28.4.0"


def _docker(*args, check=True):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


pytestmark = pytest.mark.skipif(not (shutil.which("docker") and _docker("image", "inspect", IMAGE, check=False)
                                     .returncode == 0), reason=f"needs docker and {IMAGE}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _req(url, method="GET", data=None, headers=None, opener=None, form=False):
    body, head = None, dict(headers or {})
    if data is not None:
        body = (urllib.parse.urlencode(data) if form else json.dumps(data)).encode()
        head["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    request = urllib.request.Request(url, method=method, data=body, headers=head)
    try:
        with (opener or urllib.request.build_opener(_NoRedirect)).open(request, timeout=20) as response:
            return response.status, response.headers, response.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers, exc.read().decode(errors="replace")


@pytest.fixture(scope="module")
def gitea():
    name = "oauth-" + secrets.token_hex(4)
    _docker("run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::3000", "-e", "GITEA__security__INSTALL_LOCK=true",
            "-e", "GITEA__database__DB_TYPE=sqlite3", IMAGE)
    try:
        url = "http://127.0.0.1:" + _docker("port", name, "3000/tcp").stdout.split()[0].rsplit(":", 1)[1]
        for _ in range(120):
            try:
                with urllib.request.urlopen(url + "/api/healthz", timeout=2):
                    break
            except (urllib.error.URLError, OSError):
                time.sleep(0.5)
        password = "Pw-" + secrets.token_hex(10)
        for user, admin in (("bill", True), ("qf-merger", False)):
            _docker(*(["exec", "-u", "git", name, "gitea", "admin", "user", "create", "--username", user, "--password",
                       password, "--email", f"{user}@example.invalid", "--must-change-password=false"]
                      + (["--admin"] if admin else [])))
        basic = {"Authorization": "Basic " + base64.b64encode(f"bill:{password}".encode()).decode()}
        status, _, body = _req(url + "/api/v1/user/applications/oauth2", "POST",
                               {"name": "qf-cli", "redirect_uris": ["http://127.0.0.1/callback"],
                                "confidential_client": False}, basic)
        assert status == 201, body
        yield {"url": url, "name": name, "password": password, "basic": basic, "cid": json.loads(body)["client_id"]}
    finally:
        _docker("rm", "-f", name, check=False)


def _browser(g, seen):
    """What William's browser does: sign in, approve qf-cli, follow the redirect to the listener."""
    jar = http.cookiejar.CookieJar()
    web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _NoRedirect)
    same = {"Origin": g["url"], "Sec-Fetch-Site": "same-origin"}

    def run(url):
        try:
            status, _, _ = _req(g["url"] + "/user/login", "POST", {"user_name": "bill", "password": g["password"]},
                                same, web, form=True)
            assert status == 303, status
            callback = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["redirect_uri"][0]
            # A forged callback first: refused, and the login keeps waiting.
            seen["forged"] = _req(callback + "?code=x&state=forged")[0]
            status, headers, page = _req(url, opener=web)
            if status == 200:   # the consent page
                fields = {k: html.unescape(v) for k, v in
                          re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page)}
                status, headers, _ = _req(g["url"] + "/login/oauth/grant", "POST", dict(fields, granted="true"),
                                          same, web, form=True)
            location = headers.get("Location")
            seen["redirect"] = location.split("?")[0]
            seen["callback"] = _req(location)[0]
            time.sleep(0.5)
            try:
                seen["second"] = _req(location)[0]
            except (urllib.error.URLError, OSError) as exc:
                seen["second"] = type(exc).__name__
        except Exception as exc:   # surfaces in the test, never hangs it
            seen["error"] = repr(exc)
    def start(url):
        seen["thread"] = threading.Thread(target=run, args=(url,), daemon=True)
        seen["thread"].start()
    return start


def test_login_then_webauthn_bearer_does_what_the_tools_need(gitea):
    g, seen, printed = gitea, {}, []
    token = ol.login(g["url"], g["cid"], out=printed.append, timeout=60, open_browser=False, on_url=_browser(g, seen))
    seen.pop("thread").join(15)   # its second callback comes after login() returned
    assert "error" not in seen, seen
    assert seen["forged"] == 400, "a callback with the wrong state is refused"
    assert seen["callback"] == 200 and seen["redirect"].startswith("http://127.0.0.1:")
    assert seen["second"] != 200, f"the listener closed after one good callback: {seen['second']}"
    out = "\n".join(printed)
    assert token not in out and "refresh" not in out.lower()

    # William's keys: once a WebAuthn credential exists, Gitea refuses basic auth for bill.
    _docker("exec", "-u", "git", g["name"], "sqlite3", "-cmd", ".timeout 15000", "/data/gitea/gitea.db",
            "INSERT INTO webauthn_credential (name, lower_name, user_id, credential_id, public_key, attestation_type, "
            "aaguid, sign_count, clone_warning, created_unix, updated_unix) "
            "VALUES ('key','key',1,X'0102',X'0304','none',X'00',0,0,0,0)")
    status, _, body = _req(g["url"] + "/api/v1/user", headers=g["basic"])
    assert status == 401 and "basic authorization is not allowed while WebAuthn enrolled" in body

    auth = {"Authorization": ol.bearer(token)}
    api = g["url"] + "/api/v1"
    for method, path, payload, want in (
        ("GET", "/user", None, 200),
        ("POST", "/admin/users/bill/repos", {"name": "probe", "private": True, "auto_init": True,
                                             "default_branch": "main"}, 201),
        ("PATCH", "/repos/bill/probe", {"has_actions": False}, 200),
        ("PUT", "/repos/bill/probe/collaborators/qf-merger", {"permission": "write"}, 204),
        ("POST", "/repos/bill/probe/branch_protections", {"rule_name": "main", "protected_file_patterns": ".quality/**",
                                                          "enable_merge_whitelist": True,
                                                          "merge_whitelist_usernames": ["bill"]}, 201),
        ("PATCH", "/admin/users/qf-merger", {"login_name": "qf-merger", "source_id": 0,
                                              "password": "Pw-" + secrets.token_hex(10)}, 200),
    ):
        status, _, body = _req(api + path, method, payload, auth)
        assert status == want, (method, path, status, body)
    # The PR merge, as break_glass does it through ~/qfbg (no protected file here).
    _req(api + "/repos/bill/probe/contents/notes.txt", "POST", {"new_branch": "b", "message": "m",
                                                                "content": base64.b64encode(b"x").decode()}, auth)
    status, _, body = _req(api + "/repos/bill/probe/pulls", "POST", {"head": "b", "base": "main", "title": "t"}, auth)
    number = json.loads(body)["number"]
    for _ in range(10):
        status, _, body = _req(api + f"/repos/bill/probe/pulls/{number}/merge", "POST", {"Do": "merge"}, auth)
        if not (status == 405 and "try again" in body.lower()):
            break
        time.sleep(2)
    assert status == 200, body
    # Token management stays by hand: Gitea wants basic auth there, and WebAuthn forbids it.
    assert _req(api + "/users/bill/tokens", headers=auth)[0] == 401


def test_no_sign_in_times_out_and_closes(gitea):
    with pytest.raises(ol.LoginError, match="no sign-in"):
        ol.login(gitea["url"], gitea["cid"], out=lambda *_: None, timeout=1, open_browser=False)


def test_the_pinned_client_id_parses():
    assert ol.client_id(ROOT) == "5f1936b8-ba12-4a59-a32a-c585483e35d0"
