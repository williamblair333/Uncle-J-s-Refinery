"""Interactive bootstrap. Run through the reviewed qfmc wrapper."""
import argparse
import base64
import datetime
import getpass
import json
import os
from pathlib import Path
import pwd
import secrets
import subprocess
import urllib.error
import urllib.request
import warnings

HERE = Path(__file__).resolve().parent
CONFIG = HERE.parents[1] / "config"
STATE = "/var/lib/ci-qfgate/merge"
SYSTEM = "/etc/systemd/system/"
USER = "qf-merger"
EMAIL = USER + "@localhost.invalid"
CANARY = "qf-canary/qf-restore-canary"
UNITS = ("qf-merge.timer", "qf-merge.service")
URL = "http://10.0.0.100:3000"
TOKENS = "/users/" + USER + "/tokens"


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S%f")


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def api(auth, method, path, body=None, missing=False, probe=False):
    req = urllib.request.Request(URL + "/api/v1" + path, method=method,
        headers={"Authorization": auth, "Content-Type": "application/json"},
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
            print("Gitea HTTP", exc.code)
            raise RuntimeError from None
    with response:
        if probe:
            return response.status, ""
        raw = response.read()
        return json.loads(raw) if raw else True


def sudo(*args, data=None, optional=False):
    return subprocess.run(["sudo", *args], input=data, capture_output=True,
                          check=not optional)


def authenticate():
    with warnings.catch_warnings(), open("/dev/tty", "w") as tty:
        warnings.simplefilter("error", getpass.GetPassWarning)
        auth = basic("bill", getpass.getpass("bill Gitea password: ", stream=tty))
    me = api(auth, "GET", "/user")
    if me["login"] != "bill" or me["is_admin"] is not True:
        raise RuntimeError
    return auth


def mint(auth, existing):
    password = secrets.token_urlsafe(32)
    body = {"password": password, "must_change_password": False,
            "email": EMAIL, "visibility": "private"}
    if existing:
        api(auth, "PATCH", "/admin/users/" + USER,
            dict(body, login_name=USER, source_id=0))
    else:
        api(auth, "POST", "/admin/users", dict(body, username=USER))
    return api(basic(USER, password), "POST", TOKENS,
               {"name": "qf-merge-" + stamp(), "scopes": ["write:repository"]})["sha1"]


def install(token):
    owner = ("-o", "ci-qfgate", "-g", "ci-qfgate")
    sudo("install", "-d", *owner, "-m", "0700", STATE)
    sudo("install", *owner, "-m", "0600", "/dev/stdin", STATE + "/token",
         data=token.encode())
    files = [HERE / "qf_merge.py", CONFIG / "qf-drift-repos.txt",
             CONFIG / "qf-gate-contexts.txt"]
    for source in files + [HERE / "deploy" / unit for unit in UNITS]:
        dest = SYSTEM if source.name in UNITS else STATE + "/"
        sudo("install", "-o", "root", "-g", "root", "-m", "0644",
             str(source), dest + source.name)


def critical(auth, root):
    data = api(auth, "GET", root + "/contents/.quality/tier?ref=main", missing=True)
    if data:
        for line in base64.b64decode(data["content"]).decode(errors="replace").splitlines():
            words = line.partition("#")[0].split()
            if words:
                return words[0] not in ("tool", "sketch")
    return True


def protection(auth, root, mode):
    canary = root == "/repos/" + CANARY
    path = root + "/branch_protections/main"
    rule = api(auth, "GET", path, missing=True)
    if rule is None:
        if canary and mode != "rollback":
            raise RuntimeError("missing canary protection")
        if mode == "rollback" or api(auth, "GET", root)["default_branch"] != "main":
            print(root, "no main protection")
            return True
        raise RuntimeError
    users = rule.get("merge_whitelist_usernames") or []
    if mode == "rollback":
        wanted = {"merge_whitelist_usernames": [u for u in users if u != USER]}
    elif canary:
        wanted = {"merge_whitelist_usernames": list(dict.fromkeys(users + [USER]))}
    else:
        wanted = {"merge_whitelist_usernames": list(dict.fromkeys(users + ["bill", USER]))}
        if critical(auth, root):
            wanted.update(required_approvals=max(1, rule["required_approvals"]),
                          approvals_whitelist_usernames=["bill"],
                          enable_approvals_whitelist=True)
    changes = {k: v for k, v in wanted.items() if rule.get(k) != v}
    if changes:
        print(root, "before", {k: rule.get(k) for k in changes}, "after", changes)
        if mode != "check":
            api(auth, "PATCH", path, changes)
    if canary and mode != "check":
        current = api(auth, "GET", path)
        if (USER in (current.get("merge_whitelist_usernames") or [])) != (mode == "apply"):
            print(root, "merge whitelist verification failed")
            raise RuntimeError
    return not changes


def probe(auth, token, filename):
    root = "/repos/" + CANARY
    branch = "qfmc-probe-" + stamp()
    api(auth, "POST", root + "/branches", {"old_branch_name": "main",
                                          "new_branch_name": branch})
    number = None
    try:
        api(auth, "POST", root + "/contents/" + filename,
            {"branch": branch, "message": "Protected file probe",
             "content": base64.b64encode(b"# protection probe\n").decode()})
        pr = api(auth, "POST", root + "/pulls",
                 {"title": branch, "base": "main", "head": branch})
        number = pr["number"]
        status, message = api("token " + token, "POST", root + f"/pulls/{number}/merge",
               {"Do": "merge", "head_commit_id": pr["head"]["sha"],
                "delete_branch_after_merge": False}, probe=True)
        if 200 <= status < 300:
            print("PROTECTED-FILE PROBE MERGED: do not enable")
            raise RuntimeError
        if status not in (405, 409) or "protect" not in message.lower():
            print("probe inconclusive:", status, message)
            raise RuntimeError
    finally:
        try:
            if number is not None:
                path = root + f"/pulls/{number}"
                if api(auth, "GET", path)["merged"]:
                    print("PROTECTED-FILE PROBE MERGED: do not enable")
                    raise RuntimeError
                api(auth, "PATCH", path, {"state": "closed"})
        finally:
            api(auth, "DELETE", root + "/branches/" + branch, missing=True)


def disable():
    for unit in UNITS:
        if sudo("test", "-e", SYSTEM + unit, optional=True).returncode == 0:
            if unit.endswith(".timer"):
                sudo("systemctl", "disable", "--now", unit)
            else:
                sudo("systemctl", "stop", unit)


def rollback(auth, existing):
    sudo("rm", "-f", *(SYSTEM + u for u in UNITS))
    sudo("systemctl", "daemon-reload")
    if existing:
        while True:
            batch = api(auth, "GET", TOKENS)
            if not batch:
                break
            for item in batch:
                api(auth, "DELETE", TOKENS + "/" + str(item["id"]))
    if sudo("test", "-d", STATE, optional=True).returncode == 0:
        sudo("mv", STATE, STATE + "-removed-" + stamp())


def check_host():
    info = sudo("stat", "-c", "%U %a %F", STATE + "/token", optional=True)
    secure = info.stdout.strip() == b"ci-qfgate 600 regular file"
    active = sudo("systemctl", "is-active", "--quiet", UNITS[0], optional=True).returncode == 0
    print("token owner/mode valid", secure, "timer active", active)
    print(sudo("tail", "-n", "5", STATE + "/merge.log", optional=True).stdout.decode())
    return secure and active


def execute(mode):
    auth = authenticate()
    existing = api(auth, "GET", "/users/" + USER, missing=True)
    if existing and existing["is_admin"] is not False:
        raise RuntimeError
    print(USER, "non-admin" if existing else "absent")
    repos = []
    for line in (CONFIG / "qf-drift-repos.txt").read_text().splitlines():
        repo = line.partition("#")[0].strip()
        if repo:
            repos.append(repo if "/" in repo else "bill/" + repo)
    if not repos:
        raise ValueError
    ok = bool(existing)
    if mode != "check":
        disable()
    if mode == "apply":
        token = mint(auth, existing)
        install(token)
    elif mode == "rollback":
        rollback(auth, existing)
    else:
        ok = check_host() and ok

    for repo in dict.fromkeys([*repos, CANARY]):
        root = "/repos/" + repo
        path = root + "/collaborators/" + USER
        if mode == "apply":
            api(auth, "PUT", path, {"permission": "write"})
        if mode == "check" or (repo == CANARY and mode == "apply"):
            access = api(auth, "GET", path + "/permission", missing=True)
            write = bool(access and access["permission"] == "write")
            print(repo, "write", write)
            if mode == "apply" and not write:
                raise RuntimeError
            ok &= write
        matches = protection(auth, root, mode)
        if mode == "check":
            print(repo, "protection matches", matches)
            ok &= matches
        elif mode == "rollback":
            api(auth, "DELETE", path, missing=True)
            if repo == CANARY and api(auth, "GET", path, missing=True) is not None:
                print(repo, "collaborator removal failed")
                raise RuntimeError
    if mode == "apply":
        for filename in (".quality/qfmc-probe", ".gitea/workflows/qfmc-probe.yml"):
            probe(auth, token, filename)
        sudo("systemctl", "daemon-reload")
        sudo("systemctl", "enable", "--now", UNITS[0])
    return int(mode == "check" and not ok)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", nargs="?", default="apply", choices=["apply", "check", "rollback"])
    mode = parser.parse_args(argv).mode
    try:
        if pwd.getpwuid(os.getuid()).pw_name != "bill":
            raise RuntimeError
        return execute(mode)
    except Exception:
        print("QFMC operation failed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
