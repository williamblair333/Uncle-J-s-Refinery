"""bill's Gitea login after WebAuthn: OAuth2 authorization code + PKCE (S256) with a loopback redirect.

12-19: William enrolled hardware keys. Gitea 28.4.0 then answers every basic-auth request for bill with 401 "basic
authorization is not allowed while WebAuthn enrolled", so the password + TOTP logins of ~/qfmc, ~/qfbg and ~/qfx3 stop
working. Instead William signs in in his browser, with his key, and approves the public OAuth2 app `qf-cli`; Gitea
redirects to a one-shot listener on 127.0.0.1, and the code is swapped for an access token that expires in 1 h.

Measured on the real 28.4.0 image: the token (scope null = full) works for /admin/users/<u>/repos, repo settings,
branch_protections, collaborators, PATCH /admin/users/<u> and GET /user. It does NOT work for /users/<u>/tokens (Gitea
requires basic auth there): token management stays a by-hand step in the web UI.

Rules (manager, 12-19): listen on 127.0.0.1 only, on a port the kernel picks; random state and a PKCE S256 verifier
that never leaves this process; a request with the wrong state is refused and the wait goes on; the first good callback
ends the wait and closes the listener; 5-minute timeout; the refresh token (~730 h) is dropped at once, never kept or
printed; the access token is returned to the caller only, never written anywhere. The app's client_id is not a secret
and lives in config/qf-oauth-client.txt; a public client has no client secret.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

CLIENT_FILE = "config/qf-oauth-client.txt"
TIMEOUT = 300
XDG_OPEN = "/usr/bin/xdg-open"
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_PAGE = b"<!doctype html><title>qf login</title><p>Signed in. You can close this tab and go back to the terminal.</p>"


class LoginError(RuntimeError):
    """Fixed, secret-free reasons only."""


def client_id(root: Path) -> str:
    """The pinned client_id: the first non-comment line of config/qf-oauth-client.txt."""
    return parse_client_id((Path(root) / CLIENT_FILE).read_text())


def parse_client_id(text: str) -> str:
    """Same, from the file's text: the wrappers pass the bytes they verified, never a second read of the file."""
    for line in text.splitlines():
        value = line.partition("#")[0].strip()
        if value:
            if not _UUID.fullmatch(value):
                raise LoginError(CLIENT_FILE + " does not hold a client_id")
            return value
    raise LoginError(CLIENT_FILE + " is empty")


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class _Callback(http.server.BaseHTTPRequestHandler):
    def do_GET(self):   # noqa: N802 (http.server's name)
        server = self.server
        query = urllib.parse.urlsplit(self.path)
        params = urllib.parse.parse_qs(query.query)
        state = params.get("state", [""])[0]
        if query.path != "/callback" or server.result is not None:
            self._send(404, b"not found")
            return
        if not secrets.compare_digest(state, server.state):   # a stray or forged request: refuse it, keep waiting
            server.refused += 1
            self._send(400, b"wrong state")
            return
        if "error" in params or not params.get("code"):
            server.result = ("error", "Gitea did not grant access (" + params.get("error", ["no code"])[0][:40] + ")")
        else:
            server.result = ("code", params["code"][0])
        self._send(200, _PAGE)

    def _send(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):   # the request line holds the code: never print it
        pass


def _exchange(base_url: str, cid: str, code: str, verifier: str, redirect: str) -> str:
    data = urllib.parse.urlencode({"grant_type": "authorization_code", "client_id": cid, "code": code,
                                   "code_verifier": verifier, "redirect_uri": redirect}).encode()
    request = urllib.request.Request(base_url.rstrip("/") + "/login/oauth/access_token", data=data, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded",
                                              "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        exc.close()
        raise LoginError(f"token exchange refused (HTTP {exc.code})") from None
    except (urllib.error.URLError, OSError, ValueError):
        raise LoginError("token exchange failed") from None
    body.pop("refresh_token", None)   # ~730 h of access: never kept
    token = body.get("access_token")
    if not isinstance(token, str) or not token or str(body.get("token_type", "")).lower() != "bearer":
        raise LoginError("token exchange answered without a bearer access token")
    return token


def login(base_url: str, cid: str, out=print, timeout: float = TIMEOUT, open_browser: bool = True,
          on_url=None) -> str:
    """Run the browser sign-in and return the access token (expires in 1 h). on_url is for tests only."""
    state = secrets.token_urlsafe(32)
    verifier, challenge = pkce()
    server = http.server.HTTPServer(("127.0.0.1", 0), _Callback)
    server.state, server.result, server.refused, server.timeout = state, None, 0, 0.5
    try:
        redirect = f"http://127.0.0.1:{server.server_address[1]}/callback"
        url = base_url.rstrip("/") + "/login/oauth/authorize?" + urllib.parse.urlencode(
            {"client_id": cid, "redirect_uri": redirect, "response_type": "code", "state": state,
             "code_challenge": challenge, "code_challenge_method": "S256"})
        out("Sign in to Gitea in your browser (use your security key) and approve qf-cli:\n  " + url)
        if open_browser and os.path.exists(XDG_OPEN):
            subprocess.Popen([XDG_OPEN, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            # xdg-open's own exit says nothing about whether a tab appeared (the wrappers fix PATH, q131).
            out("(asked " + XDG_OPEN + " to open it; if no browser tab appeared, open the URL yourself; "
                "it waits 5 minutes)")
        else:
            out("(open that URL yourself; it waits 5 minutes)")
        if on_url:
            on_url(url)
        deadline = time.monotonic() + timeout
        while server.result is None and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()   # one good callback, then nothing listens
    if server.result is None:
        raise LoginError("no sign-in within 5 minutes")
    kind, value = server.result
    if kind != "code":
        raise LoginError(value)
    return _exchange(base_url, cid, value, verifier, redirect)


def bearer(token: str) -> str:
    return "Bearer " + token
