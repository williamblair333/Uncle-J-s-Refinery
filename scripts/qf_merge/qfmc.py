"""Interactive bootstrap. Run through the reviewed qfmc wrapper."""
import argparse
import base64
import ctypes
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import pwd
import secrets
import subprocess
import time
import types
import urllib.error
import urllib.parse
import urllib.request

HERE = Path(__file__).resolve().parent
STATE = "/var/lib/ci-qfgate/merge"
PENDING = STATE + "-inventory.json"
INVENTORY = STATE + "/inventory.json"
SYSTEM = "/etc/systemd/system/"
USER = "qf-merger"
EMAIL = USER + "@localhost.invalid"
CANARY = "qf-canary/qf-restore-canary"
UNITS = ("qf-merge.timer", "qf-merge.service")
URL = "https://gitea.home.arpa"
TOKENS = "/users/" + USER + "/tokens"
APPROVAL_FIELDS = ("required_approvals", "enable_approvals_whitelist", "approvals_whitelist_username",
                   "approvals_whitelist_teams")


_secrets = set()


class ApplyError(RuntimeError):
    """Only use fixed messages and numeric status codes safe for the operator."""


def remember(value):
    if value:
        _secrets.add(value)
    return value


def report(*parts):
    text = " ".join(map(str, parts))
    for value in sorted(_secrets, key=len, reverse=True):
        text = text.replace(value, "[redacted]")
    # flush: stdout is the wrapper's tee pipe (block-buffered), and the sign-in URL must reach William while the
    # login waits for him (12-19, the pty test saw nothing until the 5-minute timeout).
    print(text, flush=True)


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S%f")


def basic(user, password):
    remember(password)
    return "Basic " + remember(base64.b64encode(f"{user}:{password}".encode()).decode())


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def api(auth, method, path, body=None, missing=False, probe=False, otp=None):
    headers = {"Authorization": auth, "Content-Type": "application/json"}
    if otp:
        headers["X-Gitea-OTP"] = otp
    req = urllib.request.Request(URL + "/api/v1" + path, method=method,
        headers=headers,
        data=json.dumps(body).encode() if body is not None else None)
    try:
        response = urllib.request.build_opener(NoRedirect).open(req, timeout=20)
    except urllib.error.HTTPError as exc:
        with exc:
            if probe:
                raw = exc.read()
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = {}
                message = data.get("message") if isinstance(data, dict) else None
                return exc.code, message if isinstance(message, str) else "(no Gitea message)"
            if missing and exc.code == 404:
                return None
            report("Gitea HTTP", exc.code)
            raise ApplyError(f"Gitea HTTP {exc.code}") from None
    with response:
        if probe:
            return response.status, ""
        raw = response.read()
        return json.loads(raw) if raw else True


SUDO = "/usr/bin/sudo"   # absolute: Debian puts ~/.local/bin first on PATH, where an agent could drop a fake (q131)


def sudo(*args, data=None, optional=False):
    return subprocess.run([SUDO, *args], input=data, capture_output=True,
                          check=not optional)


PR_SET_DUMPABLE = 4


def no_dump():
    """Agent sessions run as bill: with dumpable off they can't ptrace this process or read /proc/<pid>/mem, where the
    login token lives. Same as qfbg/qfx3; it matters more since 12-19, as the OAuth token can't be deleted at the end."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE)")


class Session:
    """bill's login: an Authorization header value. Nothing is minted, so there is nothing to delete afterwards."""

    def __init__(self, auth):
        self.auth = auth


# ---- bill's login after WebAuthn (12-19): browser OAuth2 PKCE through oauth_login.py --------------------------------

OAUTH = "scripts/qf_merge/oauth_login.py"
CLIENT = "config/qf-oauth-client.txt"
DRIFT = "config/qf-drift-repos.txt"
INSTALLED = ("scripts/qf_merge/qf_merge.py", "scripts/qf_merge/regent.py", DRIFT, "config/qf-gate-contexts.txt",
             *("scripts/qf_merge/deploy/" + unit for unit in UNITS))
_oauth = {}   # "module" and "client_id", set by use_pinned() from the bytes a wrapper verified
_pinned = {}  # every file the wrapper verified, rel path -> bytes (q132: install() and repositories() use these)


def pinned(rel):
    """A verified file's bytes. Never falls back to disk: a file missing here is a wrapper built without it."""
    data = _pinned.get(rel)
    if data is None:
        raise RuntimeError(rel + " is not pinned; rebuild the wrapper")
    return data


def use_pinned(pinned, root=None):
    """Compile oauth_login.py and read the client_id from the wrapper's verified bytes; nothing is read from disk.
    Keeps every pinned file for install() and repositories()."""
    for rel in (OAUTH, CLIENT):
        if rel not in pinned:
            raise RuntimeError(rel + " is not pinned; rebuild the wrapper")
    _pinned.clear()
    _pinned.update(pinned)
    module = types.ModuleType("oauth_login")
    module.__file__ = str(Path(root or HERE.parents[1]) / OAUTH)
    exec(compile(pinned[OAUTH], module.__file__, "exec"), module.__dict__)
    _oauth["module"] = module
    _oauth["client_id"] = module.parse_client_id(pinned[CLIENT].decode())
    return module


def authenticate():
    """William signs in in his browser with his security key and approves qf-cli; the access token expires in 1 h.
    Gitea refuses basic auth for bill since WebAuthn, so no password, TOTP or session token is involved any more."""
    if "module" not in _oauth:
        raise RuntimeError("oauth_login is not loaded (run through the pinned wrapper)")
    oauth = _oauth["module"]
    token = remember(oauth.login(URL, _oauth["client_id"], out=report))
    return Session(oauth.bearer(token))


def open_tty(path="/dev/tty"):
    # A tty is not seekable, so open(path, "r+") (a BufferedRandom) raises
    # io.UnsupportedOperation (12-18 12:09). Same construction as getpass.unix_getpass.
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY)
    try:
        raw = io.FileIO(fd, "r+")
    except BaseException:
        os.close(fd)
        raise
    try:
        return io.TextIOWrapper(raw, write_through=True)
    except BaseException:
        raw.close()
        raise


def verify_admin(session):
    me = api(session.auth, "GET", "/user")
    if me["login"] != "bill" or me["is_admin"] is not True:
        raise RuntimeError


class Journal:
    def __init__(self):
        self.step = "authenticate"
        self.entries = []
        self.inventory = None
        self.path = INVENTORY
        self.item = None
        self.merger_auth = None
        self.started = False
        self.mode = "apply"
        self.base = 0   # entries before this index were recorded by an earlier run (probe reuses apply's journal)

    def record(self, event):
        self.entries.append(event)
        if self.inventory is not None:
            self.save()

    def save(self):
        previous = self.step
        self.step = "inventory"
        write_state(self.path, self.inventory)
        self.step = previous


def mint(auth, existing, journal):
    journal.step = "rotate password" if existing else "create user"
    password = remember(secrets.token_urlsafe(32))
    # Set before anything is minted, so apply_failure can always revoke what mint() made.
    journal.merger_auth = basic(USER, password)
    body = {"password": password, "must_change_password": False,
            "email": EMAIL, "visibility": "private"}
    if existing:
        api(auth, "PATCH", "/admin/users/" + USER,
            dict(body, login_name=USER, source_id=0))
    else:
        api(auth, "POST", "/admin/users", dict(body, username=USER))
    journal.record("password rotated" if existing else "user created")
    journal.step = "mint token"
    name = "qf-merge-" + stamp()
    item = api(basic(USER, password), "POST", TOKENS,
               # read:user: execute() verifies the token with GET /user, which Gitea 28.4.0
               # refuses (403) without it (12-18 12:34).
               {"name": name, "scopes": ["write:repository", "read:user"]})
    journal.item = {"name": name, "id": item["id"]}
    journal.inventory["tokens"].append(name)
    journal.inventory["latest_token"] = journal.item
    journal.record("token minted")
    return remember(item["sha1"]), password


def merger_basic(auth):
    existing = api(auth, "GET", "/users/" + USER, missing=True)
    if not existing:
        return None
    password = remember(secrets.token_urlsafe(32))
    body = {"password": password, "must_change_password": False,
            "email": EMAIL, "visibility": "private"}
    api(auth, "PATCH", "/admin/users/" + USER, dict(body, login_name=USER, source_id=0))
    report("rotate password")
    return basic(USER, password)


OWNER = ("-o", "ci-qfgate", "-g", "ci-qfgate")


def exists(path):
    status = sudo("test", "-e", path, optional=True).returncode
    if status not in (0, 1):
        raise RuntimeError
    return status == 0


def read_state(name, default):
    path = os.path.join(STATE, name)
    if not exists(path):
        return default
    return json.loads(sudo("cat", path).stdout)


def write_state(name, data, mode="0600"):
    path = os.path.join(STATE, name)
    directory = os.path.dirname(path)
    temp = sudo("mktemp", path + ".XXXXXX").stdout.decode().strip()
    try:
        sudo("install", "-o", "root", "-g", "root", "-m", mode, "/dev/stdin",
             temp, data=json.dumps(data).encode())
        # GNU sync with a file operand calls fsync on that file descriptor.
        sudo("sync", temp)
        sudo("mv", "-T", temp, path)
    except Exception:
        sudo("rm", "-f", temp, optional=True)
        raise
    sudo("sync", directory)


def prepare_state(journal=None):
    sudo("install", "-d", *OWNER, "-m", "0700", STATE)
    if journal is None or journal.path == PENDING:
        sudo("mv", "-T", PENDING, INVENTORY)
        if journal:
            journal.path = INVENTORY
        sudo("sync", STATE)
        sudo("sync", os.path.dirname(STATE))


def managed_tokens(auth, recorded_ids=()):
    items = []
    page = 1
    while True:
        batch = api(auth, "GET", TOKENS + f"?limit=50&page={page}")
        if not batch:
            return items
        items.extend(t for t in batch if t["name"].startswith("qf-merge-")
                     or t["id"] in recorded_ids)
        page += 1


def revoke(auth, item):
    api(auth, "DELETE", TOKENS + "/" + str(item["id"]), missing=True)


def install(token, journal):
    journal.step = "install token"
    sudo("install", *OWNER, "-m", "0600", "/dev/stdin", STATE + "/token",
         data=token.encode())
    journal.record("installed token")
    # After the token, never before: probe trusts the id here to name the token in /token. A failure between the
    # two leaves an older id, which no longer matches inventory latest_token, so probe refuses.
    journal.step = "record token id"
    write_state(TOKEN_ID, journal.item["id"])
    journal.record("recorded token id")
    # q132: the bytes the wrapper verified go to root through stdin; the files on disk are never read again, so a
    # same-user process can't swap them between the wrapper's sha256 check and this root install.
    for rel in INSTALLED:
        name = rel.rsplit("/", 1)[1]
        dest = SYSTEM if name in UNITS else STATE + "/"
        journal.step = "install " + name
        sudo("install", "-o", "root", "-g", "root", "-m", "0644",
             "/dev/stdin", dest + name, data=pinned(rel))
        journal.record("installed " + name)


def rule_path(root, branch):
    return root + "/branch_protections/" + urllib.parse.quote(branch, safe="")


def protection(auth, root, mode, journal=None, branch="main", setup=None):
    """apply/check work on the repo's default branch, whatever it's called (q172), and add {repo: branch} to setup
    once its rule is known. rollback works on the branch it is given."""
    canary = root == "/repos/" + CANARY
    repo = root.removeprefix("/repos/")
    if not canary and mode != "rollback":
        branch = api(auth, "GET", root)["default_branch"]
    path = rule_path(root, branch)
    rule = api(auth, "GET", path, missing=True)
    lacks = ""
    if branch != "main" and mode != "rollback":
        # No rule to extend, or one that would let the bot merge a change to .quality/ or a workflow: leave the
        # branch alone. It stays off the bot's list, so the bot never merges into it.
        lacks = ("protection rule" if rule is None else
                 "" if (rule.get("protected_file_patterns") or "").strip() else "protected_file_patterns")
    if mode == "apply" and journal and not canary:
        # First take qf-merger off every branch it no longer works on, then record the new one before its PATCH: a
        # rollback after a failure at any point here still knows which branches to clean.
        recorded = journal.inventory.setdefault("branches", {})
        for old in merger_branches(repo, journal.inventory):
            if lacks or old != branch:
                protection(auth, root, "rollback", journal, old)
        if lacks:
            recorded.pop(repo, None)
        else:
            recorded[repo] = branch
        journal.save()
    if lacks:
        report(root, f"not applicable (default branch {branch}): no {lacks}")
        return None
    if rule is None:
        report(root, f"no {branch} protection")
        if mode == "apply":
            raise RuntimeError
        return False
    users = rule.get("merge_whitelist_usernames") or []
    if mode == "rollback":
        if USER not in users:   # Gitea may send null for an empty list: nothing to take out, so no PATCH
            return True
        wanted = {"merge_whitelist_usernames": [u for u in users if u != USER]}
    elif canary:
        wanted = {"merge_whitelist_usernames": list(dict.fromkeys(users + [USER]))}
    else:
        wanted = {"enable_merge_whitelist": True,
                  "merge_whitelist_usernames": list(dict.fromkeys(users + ["bill", USER]))}
    changes = {k: v for k, v in wanted.items() if rule.get(k) != v}
    if changes:
        report(root, "before", {k: rule.get(k) for k in changes}, "after", changes)
        if mode != "check":
            api(auth, "PATCH", path, changes)
            if journal:
                journal.record(f"PATCH {path} {', '.join(changes)}")
                journal.step = "verify protection " + root
                if mode == "rollback":
                    current = api(auth, "GET", path)
                    if USER in (current.get("merge_whitelist_usernames") or []):
                        raise RuntimeError
    if mode == "apply":
        current = api(auth, "GET", path)
        users = current.get("merge_whitelist_usernames") or []
        valid = USER in users
        if not canary:
            valid &= current.get("enable_merge_whitelist") is True and "bill" in users
        # qfmc never touches approvals (manager 12-18, option 2: William's gate is protected_file_patterns
        # + break-glass). Prove the PATCH left them as they were. Gitea's field is singular
        # (approvals_whitelist_username); the plural qfmc sent on 12-18 was silently ignored.
        valid &= all(current.get(k) == rule.get(k) for k in APPROVAL_FIELDS)
        if branch != "main":
            valid &= bool((current.get("protected_file_patterns") or "").strip())
        if not valid:
            report(root, "protection verification failed")
            raise ApplyError("protection readback did not match")
    if setup is not None and not canary:
        setup[repo] = branch
    return not changes


def merger_branches(repo, inventory):
    """Every branch of repo whose rule may name qf-merger: main (installs before q172 kept no record) and the record."""
    return dict.fromkeys(["main", inventory.get("branches", {}).get(repo, "main")])


PROBE_BASE = "qfmc-probe-base"   # the old canary probe branch: rollback still removes qf-merger from its whitelist
PROBE_REPO = "bill/qfmc-probe"   # where the probe runs since 12-19 (probe_repo)
PROBE_MAIN = "main"
PROBE_FILES = (".quality/qfmc-probe", ".gitea/workflows/qfmc-probe.yml")
PROOF = "probe.json"  # a probe pass: token id + installed qf_merge.py sha; enable-timer needs it
# {repo: default branch set up and verified}; qf_merge.py reads it (0644, no secret) and merges into nothing else. {}
# while an apply is unfinished, so nothing merges. No file at all (never applied) makes it fall back to main.
BRANCHES = "branches.json"
TOKEN_ID = "token-id.json"  # id of the token in /token, written by install() right after the token
MERGE_TRIES = 10


def probe_base(auth, mode, journal=None):
    """The canary branch the protected-file probe merges into.

    12-18 14:12 (PR 24): the canary's own QF workflows posted pending, then failure, on main's required contexts
    while the probe ran, so a probe into main was refused for required checks and never reached the protected-file
    check. This branch's rule copies main's protected_file_patterns, whitelists bill and qf-merger, and has no
    required checks or approvals, so the protected file is the only thing that can refuse the merge. The probe
    proves Gitea enforces the COPIED patterns against qf-merger; main's own rule is compared here, not exercised.
    """
    root = "/repos/" + CANARY
    path = root + "/branch_protections/" + PROBE_BASE
    if mode == "rollback":
        rule = api(auth, "GET", path, missing=True)
        users = (rule or {}).get("merge_whitelist_usernames") or []
        if USER in users:
            api(auth, "PATCH", path, {"merge_whitelist_usernames": [u for u in users if u != USER]})
            if USER in (api(auth, "GET", path).get("merge_whitelist_usernames") or []):
                raise RuntimeError
        return True
    patterns = (api(auth, "GET", root + "/branch_protections/main").get("protected_file_patterns") or "").strip()
    wanted = {"protected_file_patterns": patterns, "enable_merge_whitelist": True,
              "merge_whitelist_usernames": ["bill", USER], "enable_status_check": False, "required_approvals": 0}
    branch = api(auth, "GET", root + "/branches/" + PROBE_BASE, missing=True)
    rule = api(auth, "GET", path, missing=True)
    if mode == "check":
        ok = bool(patterns) and branch is not None and rule is not None \
            and all(rule.get(k) == v for k, v in wanted.items())
        report(CANARY, PROBE_BASE, "matches main's protected files", ok)
        return ok
    if not patterns:
        raise ApplyError("canary main has no protected_file_patterns")
    if branch is None:
        journal.step = "create " + PROBE_BASE
        api(auth, "POST", root + "/branches", {"old_branch_name": "main", "new_branch_name": PROBE_BASE})
        journal.record("created branch " + PROBE_BASE)
    journal.step = "protect " + PROBE_BASE
    if rule is None:
        api(auth, "POST", root + "/branch_protections", dict(wanted, rule_name=PROBE_BASE))
        journal.record("created rule " + PROBE_BASE)
    else:
        changes = {k: v for k, v in wanted.items() if rule.get(k) != v}
        if changes:
            api(auth, "PATCH", path, changes)
            journal.record(f"PATCH {path} {', '.join(changes)}")
    current = api(auth, "GET", path)
    if not all(current.get(k) == v for k, v in wanted.items()):
        raise ApplyError("probe base protection readback did not match")
    return True


def probe_repo(auth, mode, journal=None):
    """The repo the protected-file probe merges in, since 12-19 (manager option A).

    The canary probe (PRs 25, 26) got 405 "Not all required status checks successful" though qfmc-probe-base has
    status checks off: Gitea 28.4.0's IsPullCommitStatusPass also applies the REQUIRED SCOPED WORKFLOWS of the repo's
    owner and of the instance (EffectiveRequiredContexts, models/actions GetEffectiveScopedWorkflowSources), whatever
    the branch rule says. qf-canary's owner has them (the QF gate floor contexts), and the merge POST came 0.3 s after
    the PR opened, before any status. This repo has owner bill, like the governed repos, and Actions off; main's rule
    copies the canary main's protected_file_patterns, whitelists bill and qf-merger, and has no status checks or
    approvals, so only a protected file can refuse the merge. qf-merger is a collaborator only while a probe runs.
    """
    root = "/repos/" + PROBE_REPO
    if mode == "rollback":
        api(auth, "DELETE", root, missing=True)
        if api(auth, "GET", root, missing=True) is not None:
            raise RuntimeError
        return True
    patterns = (api(auth, "GET", "/repos/" + CANARY + "/branch_protections/main")
                .get("protected_file_patterns") or "").strip()
    # Standing state whitelists bill only: Gitea 28.4.0 silently drops a whitelisted user without write access, and
    # drops them again when the collaborator goes (real-image test 12-19). probe_access adds qf-merger for the probe.
    wanted = {"protected_file_patterns": patterns, "enable_merge_whitelist": True,
              "merge_whitelist_usernames": ["bill"], "enable_status_check": False, "required_approvals": 0}
    repo = api(auth, "GET", root, missing=True)
    path = root + "/branch_protections/" + PROBE_MAIN
    rule = api(auth, "GET", path, missing=True) if repo else None
    if mode == "check":
        member = repo is not None and api(auth, "GET", root + "/collaborators/" + USER, missing=True) is not None
        ok = (bool(patterns) and repo is not None and repo.get("private") is True
              and repo.get("has_actions") is False and rule is not None
              and all(rule.get(k) == v for k, v in wanted.items()) and not member)
        report(PROBE_REPO, "probe repo ready (private, Actions off, canary's protected files, no standing access)", ok)
        return ok
    if not patterns:
        raise ApplyError("canary main has no protected_file_patterns")
    if repo is None:
        journal.step = "create " + PROBE_REPO
        # The admin route: the session token has write:admin but not write:user, and POST /user/repos needs it (403
        # on the real image 12-19).
        owner, name = PROBE_REPO.split("/")
        api(auth, "POST", f"/admin/users/{owner}/repos", {"name": name, "private": True, "auto_init": True,
                                                          "default_branch": PROBE_MAIN})
        journal.record("created repo " + PROBE_REPO)
        repo = api(auth, "GET", root)
    if repo.get("has_actions") is not False or repo.get("private") is not True:
        journal.step = "settings " + PROBE_REPO
        api(auth, "PATCH", root, {"has_actions": False, "private": True})
        journal.record("set probe repo private, Actions off")
    journal.step = "protect " + PROBE_REPO
    if rule is None:
        api(auth, "POST", root + "/branch_protections", dict(wanted, rule_name=PROBE_MAIN))
        journal.record("created probe repo rule")
    else:
        changes = {k: v for k, v in wanted.items() if rule.get(k) != v}
        if changes:
            api(auth, "PATCH", path, changes)
            journal.record("updated probe repo rule " + ", ".join(changes))
    current = api(auth, "GET", path)
    repo = api(auth, "GET", root)
    if not all(current.get(k) == v for k, v in wanted.items()) or repo.get("has_actions") is not False:
        raise ApplyError("probe repo readback did not match")
    return True


def probe_access(auth, grant, journal):
    """qf-merger needs write to try the merge; it holds it only for the probe, removed with a readback."""
    path = "/repos/" + PROBE_REPO + "/collaborators/" + USER
    rule = "/repos/" + PROBE_REPO + "/branch_protections/" + PROBE_MAIN
    if grant:
        journal.step = "probe access"
        api(auth, "PUT", path, {"permission": "write"})
        journal.record("probe access granted")
        # Only now can the whitelist hold qf-merger (Gitea drops users without write); like the governed repos.
        api(auth, "PATCH", rule, {"merge_whitelist_usernames": ["bill", USER]})
        if USER not in (api(auth, "GET", rule).get("merge_whitelist_usernames") or []):
            raise ApplyError("probe repo whitelist did not take " + USER)
        return
    journal.step = "remove probe access"
    api(auth, "DELETE", path, missing=True)
    if api(auth, "GET", path, missing=True) is not None:
        raise ApplyError("probe access still present")
    users = (api(auth, "GET", rule, missing=True) or {}).get("merge_whitelist_usernames") or []   # null when empty
    if USER in users:
        api(auth, "PATCH", rule, {"merge_whitelist_usernames": ["bill"]})
        if USER in (api(auth, "GET", rule).get("merge_whitelist_usernames") or []):
            raise ApplyError("probe repo whitelist still holds " + USER)
    journal.record("probe access removed")


def probe(auth, token, filename, journal):
    remember(token)
    root = "/repos/" + PROBE_REPO
    branch = "qfmc-probe-" + stamp()
    journal.step = "probe branch " + filename
    # From and into PROBE_MAIN of PROBE_REPO (see probe_repo()): the diff is only the probe file, and no required
    # check applies.
    api(auth, "POST", root + "/branches", {"old_branch_name": PROBE_MAIN,
                                          "new_branch_name": branch})
    number = None
    try:
        journal.inventory["probe"] = {"branch": branch, "repo": PROBE_REPO}
        journal.record("created " + branch)
        journal.step = "probe file " + filename
        api(auth, "POST", root + "/contents/" + filename,
            {"branch": branch, "message": "Protected file probe",
             "content": base64.b64encode(b"# protection probe\n").decode()})
        journal.record("created " + filename)
        journal.step = "probe pull " + filename
        pr = api(auth, "POST", root + "/pulls",
                 {"title": branch, "base": PROBE_MAIN, "head": branch})
        number = pr["number"]
        journal.inventory["probe"]["number"] = number
        journal.record(f"opened PR {number}")
        journal.step = "probe merge " + filename
        # Right after a PR opens Gitea may still be computing mergeability and answers 405 "Please try again
        # later" (seen on 28.4.0 in tests/test_qfmc_real_gitea.py). Retry only that answer, bounded.
        for _ in range(MERGE_TRIES):
            status, message = api("token " + token, "POST", root + f"/pulls/{number}/merge",
                   {"Do": "merge", "head_commit_id": pr["head"]["sha"],
                    "delete_branch_after_merge": False}, probe=True)
            if not (status == 405 and "try again later" in message.lower()):
                break
            time.sleep(2)
        if 200 <= status < 300:
            journal.record(f"merged PR {number}")
            report("PROTECTED-FILE PROBE MERGED: do not enable")
            raise RuntimeError
        # Only Gitea's protected-file refusal counts (28.4.0 text, tests/test_qfmc_real_gitea.py); anything else,
        # required checks included, is inconclusive and stops the apply.
        if status != 405 or "protected file" not in message.lower():
            report("probe inconclusive:", status, message)
            if "status checks" in message.lower():
                report(f"  likely cause: a required scoped workflow now covers owner {PROBE_REPO.split('/')[0]} "
                       "or the instance (Gitea applies it whatever the branch rule says); see the qfmc README")
            raise ApplyError(f"inconclusive HTTP {status}")
    finally:
        previous = journal.step
        try:
            if number is not None:
                journal.step = "probe close " + filename
                path = root + f"/pulls/{number}"
                if api(auth, "GET", path)["merged"]:
                    if f"merged PR {number}" not in journal.entries:
                        journal.record(f"merged PR {number}")
                    report("PROTECTED-FILE PROBE MERGED: do not enable")
                    raise ApplyError("protected file merged")
                api(auth, "PATCH", path, {"state": "closed"})
                journal.inventory["probe"].pop("number")
                journal.record(f"closed PR {number}")
                journal.step = previous
        finally:
            previous = journal.step
            journal.step = "probe delete " + filename
            api(auth, "DELETE", root + "/branches/" + branch, missing=True)
            journal.inventory["probe"].pop("branch")
            if "number" not in journal.inventory["probe"]:   # rollback needs the repo of a PR still open
                journal.inventory["probe"].pop("repo", None)   # an empty record means no probe is pending
            journal.record("deleted " + branch)
            journal.step = previous


def disable(journal=None):
    for unit in UNITS:
        if exists(SYSTEM + unit):
            if unit.endswith(".timer"):
                sudo("systemctl", "disable", "--now", unit)
            else:
                sudo("systemctl", "stop", unit)
            if journal:
                journal.record("stopped " + unit)


def rollback(auth):
    failures = []

    def attempt(label, action, *args, **kwargs):
        try:
            return action(*args, **kwargs)
        except Exception:
            failures.append(label)

    def verify_off(unit):
        status = attempt("verify " + unit, sudo, "systemctl", "is-active", "--quiet",
                         unit, optional=True)
        if status and status.returncode not in (3, 4):
            failures.append(unit + " active or unverifiable")

    def finish():
        report("rollback failures", len(failures), *failures)
        return int(bool(failures))

    # First, before any step can fail: a rollback that stops halfway must not leave a pass enable-timer accepts.
    attempt("remove probe pass", sudo, "rm", "-f", STATE + "/" + PROOF)
    staged = exists(PENDING)
    try:
        inventory = read_state(PENDING if staged else INVENTORY, None)
    except Exception:
        failures.append("inventory unreadable")
        return finish()
    if inventory is None:
        parent = os.path.dirname(STATE)
        archived = exists(parent) and bool(sudo(
            "find", parent, "-maxdepth", "1", "-type", "d",
            "-name", "merge-removed-*", "-print", "-quit",
        ).stdout)
        if not archived:
            if attempt(STATE, exists, STATE):
                failures.append(STATE + " remains")
            for path in (SYSTEM + unit for unit in UNITS):
                if attempt(path, exists, path):
                    failures.append(path + " remains")
            merger_auth = attempt("rotate password", merger_basic, auth)
            if merger_auth and attempt("verify tokens", managed_tokens, merger_auth):
                failures.append("tokens remain")
            if not failures:
                report("nothing installed")
                return 0
            return finish()
        for unit in UNITS:
            verify_off(unit)
        merger_auth = attempt("rotate password", merger_basic, auth)
        if merger_auth and attempt("verify tokens", managed_tokens, merger_auth):
            failures.append("tokens remain")
        return finish()

    for unit in UNITS:
        if attempt(unit, exists, SYSTEM + unit):
            args = ("disable", "--now") if unit.endswith(".timer") else ("stop",)
            attempt(unit, sudo, "systemctl", *args, unit)
    repos = dict.fromkeys([*inventory["repos"], inventory["canary"]])
    pending = inventory.get("probe", {})
    root = "/repos/" + pending.get("repo", inventory["canary"])   # probes before 12-19 ran in the canary
    merged = {event.removeprefix("merged PR "): "" for event in inventory.get("journal", [])
              if event.startswith("merged PR ")}
    if "number" in pending:
        number = str(pending["number"])
        path = root + "/pulls/" + number
        pr = attempt("read probe", api, auth, "GET", path)
        if pr and pr["merged"]:
            merged[number] = pr.get("merge_commit_sha") or ""
        elif pr and pr.get("state") != "closed":
            attempt("close probe", api, auth, "PATCH", path, {"state": "closed"})
    for number, commit in merged.items():
        canary = root.removeprefix("/repos/")
        text = f"{canary} PR {number}" + (f" {commit}" if commit else "") + f": revert it on {canary} main by hand"
        failures.append(text)
    if "branch" in pending:
        attempt("delete probe", api, auth, "DELETE", root + "/branches/" + pending["branch"], missing=True)
    for repo in repos:
        root = "/repos/" + repo
        for branch in merger_branches(repo, inventory):
            attempt(f"{repo} {branch} protection", protection, auth, root, "rollback", None, branch)
        attempt(repo + " access", api, auth, "DELETE", root + "/collaborators/" + USER,
                missing=True)
    attempt(PROBE_BASE + " whitelist", probe_base, auth, "rollback")
    attempt(PROBE_REPO + " delete", probe_repo, auth, "rollback")
    records = attempt("token records", read_state, "tokens.json", []) or []
    if inventory.get("latest_token") and inventory["latest_token"] not in records:
        records.append(inventory["latest_token"])
    names = inventory.get("tokens", [])
    recorded_ids = {t["id"] for t in records if t["name"] in names}
    merger_auth = attempt("rotate password", merger_basic, auth)
    if merger_auth:
        listed = attempt("list tokens", managed_tokens, merger_auth, recorded_ids)
        if listed is None:
            listed = [t for t in records if t["id"] in recorded_ids]
        for item in listed:
            attempt("revoke " + item["name"], revoke, merger_auth, item)

    files = [SYSTEM + unit for unit in UNITS]
    for path in files:
        attempt(path, sudo, "rm", "-f", path)
    attempt("reload", sudo, "systemctl", "daemon-reload")

    for repo in repos:
        root = "/repos/" + repo
        for branch in merger_branches(repo, inventory):
            rule = attempt(repo + " verify rule", api, auth, "GET", rule_path(root, branch), missing=True)
            if rule and USER in (rule.get("merge_whitelist_usernames") or []):
                failures.append(f"{repo} {branch} still whitelisted")
        if attempt(repo + " verify access", api, auth, "GET",
                   root + "/collaborators/" + USER, missing=True) is not None:
            failures.append(repo + " still collaborator")
    if merger_auth and attempt("verify tokens", managed_tokens, merger_auth, recorded_ids):
        failures.append("tokens remain")
    for path in files:
        if attempt("verify " + path, exists, path):
            failures.append(path + " remains")
    for unit in UNITS:
        verify_off(unit)
    if not failures and staged:
        attempt("prepare state for archive", prepare_state)
    if not failures:
        archive = STATE + "-removed-" + stamp()
        if attempt("archive state", sudo, "mv", "-T", STATE, archive):
            attempt("sync state parent", sudo, "sync", os.path.dirname(STATE))
            report("archived", archive)
    return finish()


def check_host():
    info = sudo("stat", "-c", "%U %a %F", STATE + "/token", optional=True)
    secure = info.stdout.strip() == b"ci-qfgate 600 regular file"
    active = sudo("systemctl", "is-active", "--quiet", UNITS[0], optional=True).returncode == 0
    report("token owner/mode valid", secure, "timer active", active,
           "probe pass recorded", exists(STATE + "/" + PROOF))
    report(sudo("tail", "-n", "5", STATE + "/merge.log", optional=True).stdout.decode())
    return secure and active


def repositories():
    repos = []
    for line in pinned(DRIFT).decode().splitlines():
        repo = line.partition("#")[0].strip()
        if repo:
            repos.append(repo if "/" in repo else "bill/" + repo)
    if not repos:
        raise ValueError
    return repos


def configure(auth, repos, mode, journal=None):
    ok = True
    setup = {}
    inventory = read_state("inventory.json", {}) if mode == "check" else {}
    for repo in dict.fromkeys([*repos, CANARY]):
        root = "/repos/" + repo
        path = root + "/collaborators/" + USER
        if mode == "apply":
            journal.step = "collaborator " + repo
            api(auth, "PUT", path, {"permission": "write"})
            journal.record("granted write " + repo)
            journal.step = "verify collaborator " + repo
        if mode == "check" or (repo == CANARY and mode == "apply"):
            access = api(auth, "GET", path + "/permission", missing=True)
            write = bool(access and access["permission"] == "write")
            report(repo, "write", write)
            if mode == "apply" and not write:
                raise RuntimeError
            ok &= write
        if journal:
            journal.step = "protection " + repo
        matches = protection(auth, root, mode, journal, setup=setup)
        if mode == "check" and matches is not None:
            report(repo, "protection matches", matches)
            ok &= matches
        if mode == "check" and repo != CANARY:
            for old in merger_branches(repo, inventory):
                rule = api(auth, "GET", rule_path(root, old), missing=True) if old != setup.get(repo) else None
                if rule and USER in (rule.get("merge_whitelist_usernames") or []):
                    report(repo, f"{old} still names {USER}: run apply")
                    ok = False
    if mode == "check":
        listed = read_state(BRANCHES, None)
        if listed is None:
            report(f"no {BRANCHES}: run apply")
            ok = False
        else:
            for repo in sorted({*setup, *listed}):
                if listed.get(repo) != setup.get(repo):
                    report(repo, f"bot merges into {listed.get(repo, 'nothing')}, "
                                 f"not {setup.get(repo, 'nothing')}: run apply")
                    ok = False
    if journal:
        journal.step = "probe repo " + PROBE_REPO
    ok &= probe_repo(auth, mode, journal)
    if mode == "apply":
        # Last: every branch in setup was read back above.
        journal.step = "publish " + BRANCHES
        write_state(BRANCHES, setup, "0644")
        journal.record("published " + BRANCHES)
    return ok


def execute(mode, auth, journal):
    if mode == "rollback":
        return rollback(auth)
    journal.step = "verify account"
    existing = api(auth, "GET", "/users/" + USER, missing=True)
    if existing and existing["is_admin"] is not False:
        raise RuntimeError
    report(USER, "non-admin" if existing else "absent")
    journal.step = "read repositories"
    repos = list(dict.fromkeys(repositories()))
    if mode == "check":
        ok = check_host() and bool(existing)
        return int(not (configure(auth, repos, mode) and ok))

    journal.step = "read token records"
    records = read_state("tokens.json", [])
    journal.step = "read inventory"
    inventory = read_state("inventory.json", {"repos": [], "canary": CANARY, "tokens": []})
    if exists(PENDING):
        journal.step = "unfinished apply, run rollback"
        raise RuntimeError
    if not exists(STATE):
        journal.path = PENDING
    if inventory.get("probe"):
        journal.step = "unfinished probe from previous apply"
        raise RuntimeError
    dropped = [r for r in inventory["repos"] if r not in repos and r != CANARY]
    inventory["journal"] = journal.entries
    inventory.pop("cleanup", None)
    journal.inventory = inventory
    journal.save()
    journal.started = True
    journal.step = "disable timer and service"
    disable(journal)
    journal.step = "state directory"
    prepare_state(journal)
    journal.record("state directory prepared")
    journal.step = "empty " + BRANCHES
    write_state(BRANCHES, {}, "0644")   # until configure() publishes the new list, the bot merges nothing
    journal.step = "clear old probe pass"
    sudo("rm", "-f", STATE + "/" + PROOF)
    journal.step = "mint token"
    token, merger_password = mint(auth, existing, journal)
    merger_auth = basic(USER, merger_password)
    journal.merger_auth = merger_auth
    journal.step = "token records"
    records.append(journal.item)
    write_state("tokens.json", records)
    journal.record("token records installed")
    install(token, journal)
    journal.step = "verify token"
    if api("token " + token, "GET", "/user")["login"] != USER:
        raise RuntimeError
    journal.step = "list old tokens"
    for old in managed_tokens(merger_auth):
        if old["id"] != journal.item["id"]:
            journal.step = "revoke old token"
            revoke(merger_auth, old)
            journal.record(f"revoked token {old['id']}")
    for repo in dropped:
        root = "/repos/" + repo
        journal.step = "remove protection membership " + repo
        for branch in merger_branches(repo, inventory):
            protection(auth, root, "rollback", journal, branch)
        inventory.get("branches", {}).pop(repo, None)
        journal.step = "remove collaborator " + repo
        path = root + "/collaborators/" + USER
        api(auth, "DELETE", path, missing=True)
        journal.record("removed collaborator " + repo)
        if api(auth, "GET", path, missing=True) is not None:
            raise RuntimeError
        report("removed", USER, "from", repo)
    inventory["repos"] = repos
    journal.save()
    journal.step = "reload systemd"
    sudo("systemctl", "daemon-reload")
    journal.record("systemd reloaded")
    configure(auth, repos, mode, journal)   # last: it ends by publishing the bot's list
    # 12-18: four live probes inside apply failed with a 405 a 28.4.0 container never reproduces. Apply now stops
    # here with the timer off; `probe` must pass, then `enable-timer` starts it (shrink scope, option a).
    journal.record("probe not run")
    report("probe not run, timer left off. Next: bash ~/qfmc probe, then bash ~/qfmc enable-timer")
    return 0


def installed_sha():
    return hashlib.sha256(sudo("cat", STATE + "/qf_merge.py").stdout).hexdigest()


def run_probe(auth, journal):
    """Probe the installed qf-merger token in PROBE_REPO; a pass writes PROOF for enable-timer.

    It creates or repairs PROBE_REPO itself (probe_repo apply), so an existing install needs no re-apply."""
    journal.step = "read inventory"
    if exists(PENDING):
        raise ApplyError("unfinished apply, run rollback")
    inventory = read_state("inventory.json", None)
    item = (inventory or {}).get("latest_token") or {}
    if item.get("id") is None:
        raise ApplyError("no apply recorded, run apply first")
    if inventory.get("probe"):
        raise ApplyError("unfinished probe, run rollback")
    if read_state(TOKEN_ID, None) != item["id"]:
        raise ApplyError("installed token is not the latest apply's, run apply")
    # Probe events join the persisted apply journal that rollback reads; a stale cleanup list goes.
    journal.entries = inventory.setdefault("journal", [])
    journal.base = len(journal.entries)   # apply_failure reports only what this run adds
    inventory.pop("cleanup", None)
    journal.inventory = inventory
    journal.started = True  # apply_failure then confirms the timer is off
    journal.step = "clear old probe pass"
    sudo("rm", "-f", STATE + "/" + PROOF)
    journal.step = "probe repo " + PROBE_REPO
    probe_repo(auth, "apply", journal)
    journal.step = "read token"
    token = remember(sudo("cat", STATE + "/token").stdout.decode().strip())
    journal.step = "verify token"
    if api("token " + token, "GET", "/user")["login"] != USER:
        raise RuntimeError
    sha = installed_sha()
    try:
        probe_access(auth, True, journal)   # inside the try: a grant that fails half-way is removed too (review)
        for filename in PROBE_FILES:
            probe(auth, token, filename, journal)
    except BaseException:
        failed_step = journal.step   # the report must name the step that failed, not this cleanup
        try:
            probe_access(auth, False, journal)
        except BaseException:   # a second Ctrl-C here still prints the WARN
            report(f"WARN {USER} may still be a collaborator on {PROBE_REPO}: bash ~/qfmc rollback deletes the repo")
        journal.step = failed_step
        raise
    probe_access(auth, False, journal)
    journal.step = "record probe pass"
    write_state(PROOF, {"token_id": item["id"], "qf_merge_sha256": sha,
                        "passed_at": datetime.datetime.now(datetime.timezone.utc).isoformat()})
    journal.record("probe passed")
    report("probe passed. Next: bash ~/qfmc enable-timer")
    return 0


def enable_timer(journal):
    """Start qf-merge.timer only when PROOF matches the installed token and qf_merge.py."""
    journal.step = "read probe pass"
    if exists(PENDING):
        raise ApplyError("unfinished apply, run rollback")
    inventory = read_state("inventory.json", {})
    proof = read_state(PROOF, None)
    token_id = (inventory.get("latest_token") or {}).get("id")
    if not proof:
        raise ApplyError("no probe pass recorded, run probe")
    if inventory.get("probe") or token_id is None or proof.get("token_id") != token_id:
        raise ApplyError("probe pass is for another token, run probe")
    if proof.get("qf_merge_sha256") != installed_sha():
        raise ApplyError("qf_merge.py changed since the probe, run probe")
    journal.started = True  # a failure from here on disables the timer again
    journal.step = "reload systemd"
    sudo("systemctl", "daemon-reload")
    journal.step = "enable timer"
    sudo("systemctl", "enable", "--now", UNITS[0])
    journal.record("timer enabled")
    if not check_host():
        raise ApplyError("timer or token check failed after enable")  # apply_failure turns the timer off
    return 0


def apply_failure(auth, journal, error):
    # Never echo exception text, which can include credentials or response bodies.
    reason = type(error).__name__
    if isinstance(error, ApplyError):
        reason = str(error)
    elif isinstance(error, subprocess.CalledProcessError):
        reason += f" (exit {error.returncode})"
    elif isinstance(error, OSError) and error.errno:
        reason += " " + os.strerror(error.errno)
    report("Failed:", journal.step, reason)
    # Only this run's own entries: a probe reuses apply's persisted journal, and listing apply's steps after a failed
    # probe read as if the probe had changed them (12-19 "Remaining: ... — bash ~/qfmc rollback").
    own = journal.entries[journal.base:]
    report("Completed:", ", ".join(own) or "none")
    cleanup = []
    remaining = []
    if not journal.started:
        cleanup.append("timer unchanged")
    else:
        try:
            disable()
            cleanup.append("timer left off")
        except Exception:
            remaining.append("timer stop unconfirmed")
    if journal.item:
        try:
            if not journal.merger_auth:
                raise RuntimeError
            revoke(journal.merger_auth, journal.item)
            cleanup.append("token revoked")
        except Exception:
            remaining.append("token revocation failed")
    if journal.inventory is not None:
        cleanup.extend(event for event in own if event.startswith(("closed PR ", "deleted qfmc-probe-",
                                                                   "probe access removed")))
        journal.inventory["cleanup"] = cleanup
        if journal.inventory.get("probe"):
            remaining.append("unfinished probe in " + (journal.inventory["probe"].get("repo") or CANARY))
        try:
            journal.save()
        except Exception:
            remaining.append("inventory write failed")
    for prefix, label in (("state directory", "archive state"), ("installed qf-merge.", "remove units"),
                          ("granted write", "remove access"), ("PATCH ", "review protection changes"),
                          ("merged PR", "manually revert merged probe"),
                          ("user created", "account retained"), ("password rotated", "password changed")):
        if any(event.startswith(prefix) for event in own):
            remaining.append(label)
    if own.count("probe access granted") > own.count("probe access removed"):
        remaining.append(f"remove {USER} from {PROBE_REPO}")
    report("Cleanup:", ", ".join(cleanup) or "none confirmed")
    if remaining:
        report("Remaining:", ", ".join(remaining), "— bash ~/qfmc rollback")
    elif journal.mode == "apply":
        report("Remaining: no confirmed changes — bash ~/qfmc rollback")
    else:
        report("Remaining: nothing this run changed is left. The install is intact: fix the cause, then "
               "bash ~/qfmc probe-and-enable")
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", nargs="?", default="apply",
                        choices=["apply", "check", "rollback", "probe", "enable-timer", "probe-and-enable"])
    mode = parser.parse_args(argv).mode
    journal = Journal()
    journal.mode = mode
    session = None
    try:
        journal.step = "verify local user"
        if pwd.getpwuid(os.getuid()).pw_name != "bill":
            raise RuntimeError
        if mode == "enable-timer":  # no Gitea call: trusts only PROOF and the installed files
            return enable_timer(journal)
        journal.step = "authenticate"
        no_dump()
        session = authenticate()
        verify_admin(session)
        if mode == "probe":
            return run_probe(session.auth, journal)
        if mode == "probe-and-enable":
            # One session (12-19, William: "takes too long"): one browser sign-in instead of two runs with a login
            # each. enable_timer still trusts only PROOF.
            run_probe(session.auth, journal)
            return enable_timer(journal)
        return execute(mode, session.auth, journal)
    except (Exception, KeyboardInterrupt) as error:
        if mode in ("apply", "probe", "enable-timer", "probe-and-enable"):
            return apply_failure(session.auth if session else None, journal, error)
        report("QFMC operation failed")
        return 1
    finally:
        # The access token can't be deleted through the API; it expires 1 h after the sign-in.
        _secrets.clear()


if __name__ == "__main__":
    PINNED = globals().get("PINNED")
    if not isinstance(PINNED, dict):
        raise SystemExit("qfmc: run it through ~/qfmc (the pinned wrapper), not from the working tree")
    use_pinned(PINNED)
    raise SystemExit(main())
