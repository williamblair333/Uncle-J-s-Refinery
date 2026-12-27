"""qfx3 against the REAL Gitea 28.4.0 image and, end to end, REAL sudo 1.9.15p5 + git (12-19).

Gitea access is William's browser sign-in (oauth_login.py, since WebAuthn on bill's account refuses basic auth). Here
the "browser" is the headless one from tests/test_oauth_login_real_gitea.py: it signs in as bill, approves the public
app qf-cli and follows the redirect to the loopback listener, as William's browser will.

In process: the collaborator step and its undo with the OAuth token, no token minted, revoke's 12-hour refusal, and
revoke's proof with a real stored credential (works as bill before, 401 after the by-hand delete; stops on an
already-dead or someone else's credential). End to end: make_qfx3 renders ~/qfx3 from a clean checkout, and bash
runs it as bill on a real pty inside a sudo container on Gitea's docker network: apply (hosts y, browser sign-in
driven from inside the box where the listener lives, both sudo proofs), revoke refused, undo. Only systemctl is
faked there (no systemd in a container; it answers "timer active").

WebAuthn itself is not enrolled here (the setup calls use bill's basic auth); test_oauth_login_real_gitea.py proves
the OAuth token works with it enrolled. Skips when docker or an image is missing (CI job containers have no docker).
"""
import base64
import json
import secrets
import shutil
import subprocess
import sys
import time
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tests.test_oauth_login_real_gitea import _browser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "qf_x3"))
import make_qfx3  # noqa: E402
import qfx3  # noqa: E402

GITEA = "docker.gitea.com/gitea:28.4.0"
SUDO_IMAGE = "ghcr.io/catthehacker/ubuntu:act-24.04"
UNIX_PW = "Unix-pw-1"


def _docker(*args, check=True):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def _have(image):
    return bool(shutil.which("docker")) and _docker("image", "inspect", image, check=False).returncode == 0


pytestmark = pytest.mark.skipif(not _have(GITEA), reason=f"needs docker and {GITEA}")


def _call(url, auth, method, path, body=None):
    req = urllib.request.Request(url + "/api/v1" + path, method=method,
                                 headers={"Authorization": auth, "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=20) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


def _status(url, auth, path):
    try:
        _call(url, auth, "GET", path)
        return 200
    except urllib.error.HTTPError as exc:
        return exc.code


@pytest.fixture(scope="module")
def gitea():
    tag = secrets.token_hex(4)
    net = "qfx3net-" + tag
    name = "qfx3-gitea-" + tag
    _docker("network", "create", net)
    _docker("run", "-d", "--rm", "--name", name, "--network", net, "--network-alias", "gitea",
            "-p", "127.0.0.1::3000", "-e", "GITEA__security__INSTALL_LOCK=true",
            "-e", "GITEA__database__DB_TYPE=sqlite3", "-e", "GITEA__service__DISABLE_REGISTRATION=true", GITEA)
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
        app = _call(url, bill, "POST", "/user/applications/oauth2",
                    {"name": "qf-cli", "redirect_uris": ["http://127.0.0.1/callback"], "confidential_client": False})
        yield {"url": url, "bill": bill, "password": password, "net": net, "name": name, "cid": app["client_id"]}
    finally:
        _docker("rm", "-f", name, check=False)
        _docker("network", "rm", net, check=False)


@pytest.fixture
def repos(gitea):
    """Fresh bill/skillforge (agent-bot not a collaborator) and bill/write_well (agent-bot read) per test."""
    g = gitea
    for repo in ("skillforge", "write_well"):
        if _status(g["url"], g["bill"], f"/repos/bill/{repo}") == 200:
            _call(g["url"], g["bill"], "DELETE", f"/repos/bill/{repo}")
        _call(g["url"], g["bill"], "POST", "/user/repos", {"name": repo, "auto_init": True, "default_branch": "main"})
    _call(g["url"], g["bill"], "PUT", "/repos/bill/write_well/collaborators/agent-bot", {"permission": "read"})
    for name in _tokens(g):
        _call(g["url"], g["bill"], "DELETE", f"/users/bill/tokens/{name}")
    return g


def _tokens(g):
    return {t["name"]: t for t in _call(g["url"], g["bill"], "GET", "/users/bill/tokens?limit=50")}


def _perm(g, repo):
    if _status(g["url"], g["bill"], f"/repos/{repo}/collaborators/agent-bot") != 200:   # 204 member, 404 not
        return None
    return _call(g["url"], g["bill"], "GET", f"/repos/{repo}/collaborators/agent-bot/permission")["permission"]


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
        line = self.lines.pop(0) if self.lines else ""
        if callable(line):   # William's by-hand step, done before he answers
            line = line()
        return line + "\n" if line is not None else ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def q(gitea, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    pinned = {rel: (ROOT / rel).read_bytes() for rel in make_qfx3.MANIFEST_FILES}
    mod = qfx3.load("qfmc_x3", qfx3.QFMC, pinned, ROOT)
    mod.use_pinned(pinned, ROOT)
    monkeypatch.setattr(mod, "URL", gitea["url"])
    real = mod._oauth["module"]
    mod.logins = []

    def browser_login(url, cid, out=print, **kwargs):   # the real oauth_login.login, the headless browser
        seen = {}
        token = real.login(url, cid, out=out, timeout=60, open_browser=False, on_url=_browser(gitea, seen))
        seen.pop("thread").join(15)
        assert "error" not in seen, seen
        mod.logins.append(seen["redirect"])
        return token

    mod._oauth.update(module=types.SimpleNamespace(login=browser_login, bearer=real.bearer), client_id=gitea["cid"])
    return mod


# ---- in process -------------------------------------------------------------------------------------------------------

def test_collaborator_adds_raises_and_undo_puts_back_with_the_oauth_token(repos, q):
    g = repos
    session = qfx3.login(q)
    assert session.auth.startswith("Bearer ") and len(q.logins) == 1
    entry = qfx3.collaborator(q, session.auth, q.report)
    assert entry == {"added": ["bill/skillforge"], "raised": {"bill/write_well": "read"}}
    assert _perm(g, "bill/skillforge") == "write" and _perm(g, "bill/write_well") == "write"
    again = qfx3.collaborator(q, session.auth, q.report)   # a rerun changes nothing and records nothing
    assert again == {"added": [], "raised": {}}
    qfx3.undo_collaborator(q, session.auth, entry, q.report)
    assert _perm(g, "bill/skillforge") is None and _perm(g, "bill/write_well") == "read"
    assert _tokens(g) == {}, "the sign-in mints no token, so nothing is left behind"


def test_a_missing_repo_refuses_before_any_change(repos, q):
    g = repos
    _call(g["url"], g["bill"], "DELETE", "/repos/bill/write_well")
    session = qfx3.login(q)
    with pytest.raises(qfx3.Refused):
        qfx3.collaborator(q, session.auth, q.report)
    assert _perm(g, "bill/skillforge") is None


def _journal(tmp_path, checks, applied=True):
    j = qfx3.Journal(tmp_path / "journal.json")
    j.data.update({"hosts": ["gitea.home.arpa"], "checks": checks})
    if applied:
        j.data["applied"] = 1.0
    j.save()
    return j


N = 100_000


@pytest.mark.parametrize("checks, applied, why", [
    ([], False, "apply has not finished"),
    ([], True, "last check did not pass"),
    ([{"at": N - 50_000, "ok": True}, {"at": N - 100, "ok": False}], True, "last check did not pass"),
    ([{"at": N - 50_000, "ok": True}, {"at": N - 40_000, "ok": False}, {"at": N - 100, "ok": True}], True,
     "under 12 h"),
    # review 12-19: one passing check 13 h ago, nothing since, is not enough
    ([{"at": N - 50_000, "ok": True}], True, "over an hour old"),
    ([{"at": N - 50_000, "ok": True}, {"at": N - 100, "ok": True}], True, None),
])
def test_revoke_refusals(tmp_path, checks, applied, why):
    got = qfx3.revoke_refusal(_journal(tmp_path, checks, applied), N)
    assert got is None if why is None else why in got


def test_a_collaborator_step_cut_off_between_repos_is_still_undone(repos, q, tmp_path, monkeypatch):
    """Review 12-19: the step used to journal only at the end, so a grant made before a failure was never undone."""
    g = repos
    journal = qfx3.Journal(tmp_path / "journal.json")
    progress = journal.data.setdefault("collaborator_progress", {"added": [], "raised": {}})
    real_api = q.api

    def flaky(auth, method, path, *args, **kwargs):
        if method == "PUT" and "write_well" in path:
            raise q.ApplyError("Gitea HTTP 500")
        return real_api(auth, method, path, *args, **kwargs)

    session = qfx3.login(q)
    try:
        monkeypatch.setattr(q, "api", flaky)
        with pytest.raises(q.ApplyError):
            qfx3.collaborator(q, session.auth, q.report, progress, journal.save)
        monkeypatch.setattr(q, "api", real_api)
        assert _perm(g, "bill/skillforge") == "write"
        saved = qfx3.Journal(tmp_path / "journal.json").data["collaborator_progress"]
        assert "bill/skillforge" in saved["added"]
        qfx3.undo_collaborator(q, session.auth, saved, q.report)
        assert _perm(g, "bill/skillforge") is None and _perm(g, "bill/write_well") == "read"
    finally:
        monkeypatch.setattr(q, "api", real_api)


def _revoke_setup(g, tmp_path, secret, now):
    journal = _journal(tmp_path, [{"at": now - 13 * 3600, "ok": True}, {"at": now - 60, "ok": True}])
    backup = tmp_path / "credential-backup.json"   # step 2's backup: the stored credential in plain text
    backup.write_text(json.dumps([{"protocol": "https", "host": "gitea.home.arpa", "username": "bill",
                                   "password": secret},
                                  {"protocol": "https", "host": "192.0.2.7:3000", "username": "bill",
                                   "password": secret}]))
    journal.data["steps"]["credential"] = {"removed": ["gitea.home.arpa", "192.0.2.7:3000"], "backup": str(backup)}
    journal.save()
    return journal, backup


def test_revoke_proves_the_by_hand_delete_with_the_stored_credential(repos, q, tmp_path, capsys):
    g = repos
    item = _call(g["url"], g["bill"], "POST", "/users/bill/tokens",
                 {"name": "automation", "scopes": ["write:repository", "read:user"]})
    token = item["sha1"]
    now = time.time()
    journal, backup = _revoke_setup(g, tmp_path, token, now)
    # Under 12 h: refused, token untouched.
    early = _journal(tmp_path / "e", [{"at": now - 11 * 3600, "ok": True}])
    with pytest.raises(qfx3.Refused):
        qfx3.mode_revoke(q, early, lambda: Tty([]), now)
    # NO: refused, nothing changed.
    with pytest.raises(qfx3.Refused):
        qfx3.mode_revoke(q, journal, lambda: Tty(["NO"]), now)
    # DONE without deleting it: the credential still works, so revoke fails and keeps the backup.
    with pytest.raises(RuntimeError, match="still answers 200"):
        qfx3.mode_revoke(q, journal, lambda: Tty(["DONE"]), now)
    assert backup.exists() and not qfx3.Journal(tmp_path / "journal.json").data.get("revoked")
    assert "automation" in _tokens(g)

    def william_deletes_it():
        _call(g["url"], g["bill"], "DELETE", f"/users/bill/tokens/{item['id']}")
        return "DONE"

    assert qfx3.mode_revoke(q, journal, lambda: Tty([william_deletes_it]), now) == 0
    assert "automation" not in _tokens(g)
    saved = qfx3.Journal(tmp_path / "journal.json").data
    assert saved["revoked"] and saved["revoke_verified"] is True
    assert not backup.exists() and saved["steps"]["credential"]["backup"] is None
    out = capsys.readouterr().out
    assert "stored credential works now: GET /user answers 200 as bill" in out
    assert "user/settings/applications > Access Tokens > Delete next to 'automation'" in out
    assert "token automation revoked: the stored credential now answers 401" in out
    assert "deleted the credential backup" in out and "Generate New Token" in out
    assert token not in out and g["password"] not in out
    # A second revoke is refused: the journal says it is done.
    with pytest.raises(qfx3.Refused, match="already revoked"):
        qfx3.mode_revoke(q, qfx3.Journal(tmp_path / "journal.json"), lambda: Tty(["DONE"]), now)


def test_revoke_stops_when_the_stored_credential_proves_nothing(repos, q, tmp_path):
    """Pre-mortem 12-19: any string that is not a live token answers 401, so a dead credential can't prove a delete."""
    g = repos
    now = time.time()
    journal, backup = _revoke_setup(g, tmp_path, "not-a-live-token-" + secrets.token_hex(8), now)
    with pytest.raises(qfx3.Refused, match="already answers 401"):
        qfx3.mode_revoke(q, journal, lambda: Tty(["DONE"]), now)
    assert backup.exists() and not qfx3.Journal(tmp_path / "journal.json").data.get("revoked")
    # Someone else's live token: refused too, deleting bill's `automation` would not touch it.
    agent = "Basic " + base64.b64encode(f"agent-bot:{g['password']}".encode()).decode()
    other = _call(g["url"], agent, "POST", "/users/agent-bot/tokens", {"name": "x" + secrets.token_hex(3),
                                                                     "scopes": ["read:user"]})["sha1"]
    journal, backup = _revoke_setup(g, tmp_path / "o", other, now)
    with pytest.raises(qfx3.Refused, match="belongs to agent-bot"):
        qfx3.mode_revoke(q, journal, lambda: Tty(["DONE"]), now)
    assert backup.exists()


def test_hosts_y_and_n_paths():
    tty = Tty(["y"])
    assert qfx3.discover_hosts(tty, "192.0.2.7") == ["gitea.home.arpa", "192.0.2.7:3000"]
    tty = Tty(["n", "bad host!", "git.example:3000", ""])
    assert qfx3.discover_hosts(tty, None) == ["gitea.home.arpa", "git.example:3000"]
    assert qfx3.discover_hosts(Tty(["y"]), "2001:db8::1") == ["gitea.home.arpa", "[2001:db8::1]:3000"]


# ---- end to end: the built wrapper, as bill, on a pty, real sudo + real git + real Gitea ------------------------------

# Runs inside the box: answers the y/n and sudo prompts on the pty, and plays William's browser when the sign-in URL
# appears (the loopback listener is inside the box, so the browser must be too).
DRIVE = r'''
import html, http.cookiejar, os, pty, re, select, sys, threading, time, urllib.error, urllib.parse, urllib.request
answers = {"[y/n]:": "y", "Password:": sys.argv[3], "password for bill": sys.argv[3]}
base = "http://gitea:3000"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def req(opener, url, data=None):
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    head = {"Origin": base, "Sec-Fetch-Site": "same-origin"}
    if body:
        head["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        with opener.open(urllib.request.Request(url, data=body, headers=head), timeout=20) as r:
            return r.status, r.headers, r.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers, exc.read().decode(errors="replace")

def browser(url):
    web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedirect)
    req(web, base + "/user/login", {"user_name": "bill", "password": sys.argv[2]})
    status, headers, page = req(web, url)
    if status == 200:
        fields = {k: html.unescape(v) for k, v in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page)}
        status, headers, _ = req(web, base + "/login/oauth/grant", dict(fields, granted="true"))
    req(urllib.request.build_opener(NoRedirect), headers["Location"])

# From a shell that stays open, as William runs it. The wrapper's last line goes through a background tee: started
# directly, the terminal closes with the wrapper and can kill tee first. Each run adds one DONE line to the same log.
log = "/home/bill/.local/state/quality-framework/william-run.log"
shell = """count() { grep -c '=== DONE' "$1" 2>/dev/null || true; }
n=$(count "$0"); bash "$@"; rc=$?
for _ in {1..100}; do m=$(count "$0"); [ "${m:-0}" -gt "${n:-0}" ] && break; sleep 0.1; done; exit $rc"""
pid, fd = pty.fork()
if pid == 0:
    os.execv("/bin/bash", ["bash", "-c", shell, log, "/home/bill/qfx3"] + sys.argv[1:2])
seen, done, signed, deadline = b"", {}, 0, time.monotonic() + 300
while time.monotonic() < deadline:
    if select.select([fd], [], [], 0.3)[0]:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        seen += chunk
    text = seen.decode(errors="replace")
    for prompt, answer in answers.items():
        n = text.count(prompt)
        if n > done.get(prompt, 0):
            done[prompt] = n
            os.write(fd, answer.encode() + b"\n")
    urls = re.findall(r"(http://gitea:3000/login/oauth/authorize\?\S+)\s", text)  # the whole URL: a read can end inside it
    if len(urls) > signed:
        signed = len(urls)
        threading.Thread(target=browser, args=(urls[-1],), daemon=True).start()
_, status = os.waitpid(pid, 0)
sys.stdout.write(seen.decode(errors="replace"))
sys.exit(os.WEXITSTATUS(status))
'''


@pytest.mark.skipif(not _have(SUDO_IMAGE), reason=f"needs {SUDO_IMAGE}")
def test_the_built_wrapper_end_to_end(repos, tmp_path):
    g = repos
    _call(g["url"], g["bill"], "POST", "/users/bill/tokens", {"name": "automation", "scopes": ["read:user"]})
    # A clean checkout holding exactly the pinned files: qfmc pointed at the Gitea container's network alias, and the
    # throwaway Gitea's own qf-cli client_id.
    repo = tmp_path / "repo"
    for rel in make_qfx3.MANIFEST_FILES + (make_qfx3.TEMPLATE,):
        dest = repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = (ROOT / rel).read_bytes()
        if rel == qfx3.QFMC:
            data = data.replace(b'URL = "https://gitea.home.arpa"', b'URL = "http://gitea:3000"', 1)
        if rel == "config/qf-oauth-client.txt":
            data = g["cid"].encode() + b"\n"
        dest.write_bytes(data)
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "b"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    wrapper = make_qfx3.render(repo)
    box = "qfx3-box-" + secrets.token_hex(4)
    _docker("run", "-d", "--rm", "--name", box, "--network", g["net"], "--entrypoint", "sleep", SUDO_IMAGE, "900")
    try:
        def root(cmd, check=True):
            return subprocess.run(["docker", "exec", box, "sh", "-c", cmd], capture_output=True, text=True,
                                  check=check)

        def as_bill(*argv):
            return subprocess.run(["docker", "exec", "-u", "bill", "-e", "HOME=/home/bill", box, *argv],
                                  capture_output=True, text=True)

        gitea_ip = root("getent hosts gitea").stdout.split()[0]
        root(f"/usr/sbin/useradd -m -s /bin/bash bill && echo 'bill:{UNIX_PW}' | /usr/sbin/chpasswd "
             "&& printf 'bill ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/90-bill && chmod 0440 /etc/sudoers.d/90-bill"
             f" && echo '{gitea_ip} gitea.home.arpa' >> /etc/hosts"
             # qfx3 calls /usr/bin/systemctl by absolute path under a fixed PATH (review 2): fake it in place, in this
             # throwaway box only (no systemd in a container).
             " && printf '#!/bin/sh\\nexit 0\\n' > /usr/bin/systemctl && chmod 755 /usr/bin/systemctl")
        for path in root("grep -rlE 'NOPASSWD' /etc/sudoers /etc/sudoers.d | grep -v 90-bill", check=False).stdout.split():
            root(f"sed -i 's/NOPASSWD://' {path}")
        assert root("visudo -c").returncode == 0
        root(f"mkdir -p {repo.parent}")
        _docker("cp", str(repo), f"{box}:{repo}")
        root(f"chown -R bill:bill {tmp_path}")
        (tmp_path / "qfx3").write_text(wrapper)
        (tmp_path / "drive.py").write_text(DRIVE)
        _docker("cp", str(tmp_path / "qfx3"), f"{box}:/home/bill/qfx3")
        _docker("cp", str(tmp_path / "drive.py"), f"{box}:/home/bill/drive.py")
        root("touch /home/bill/qfbg && chown bill:bill /home/bill/qfx3 /home/bill/drive.py /home/bill/qfbg")
        as_bill("git", "config", "--global", "credential.helper", "store")
        for host in ("gitea.home.arpa", f"{gitea_ip}:3000"):
            assert as_bill("sh", "-c", f"printf 'protocol=https\\nhost={host}\\nusername=bill\\npassword=fake-{host}"
                                       f"\\n\\n' | git credential approve").returncode == 0

        def drive(mode):
            return as_bill("python3", "/home/bill/drive.py", mode, g["password"], UNIX_PW)

        r = drive("apply")
        assert r.returncode == 0, r.stdout
        out = r.stdout
        assert "CHECK PASSED" in out and "=== DONE QFX3 rc=0 (ok)" in out, out
        assert "Sign in to Gitea in your browser" in out and "URL yourself" in out, out
        assert f"{gitea_ip}:3000" in out and "Gitea password" not in out and "TOTP" not in out, out
        assert g["password"] not in out
        assert root("cat /etc/sudoers.d/90-bill").stdout == "bill ALL=(ALL) PASSWD: ALL\n"
        assert as_bill("sudo", "-n", "true").returncode != 0
        fill = as_bill("sh", "-c", "printf 'protocol=https\\nhost=gitea.home.arpa\\n\\n' | "
                                   "GIT_TERMINAL_PROMPT=0 git credential fill")
        assert "password=" not in fill.stdout
        assert _perm(g, "bill/skillforge") == "write" and _perm(g, "bill/write_well") == "write"
        assert list(_tokens(g)) == ["automation"], "no token minted by the run"
        log = root("cat /home/bill/.local/state/quality-framework/william-run.log").stdout
        assert "START QFX3" in log and "=== DONE QFX3 rc=0 (ok)" in log, log

        r = drive("revoke")   # checks have passed for seconds, not 12 h
        assert r.returncode == 3 and "under 12 h" in r.stdout, r.stdout
        assert "automation" in _tokens(g)

        r = drive("undo")
        assert r.returncode == 0 and "UNDO DONE" in r.stdout, r.stdout
        assert root("cat /etc/sudoers.d/90-bill").stdout == "bill ALL=(ALL) NOPASSWD: ALL\n"
        assert as_bill("sudo", "-n", "true").returncode == 0
        fill = as_bill("sh", "-c", "printf 'protocol=https\\nhost=gitea.home.arpa\\n\\n' | git credential fill")
        assert "password=fake-gitea.home.arpa" in fill.stdout
        assert _perm(g, "bill/skillforge") is None and _perm(g, "bill/write_well") == "read"
    finally:
        _docker("rm", "-f", box, check=False)
