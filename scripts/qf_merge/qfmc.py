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


_secrets = set()


def remember(value):
    if value:
        _secrets.add(value)
    return value


def report(*parts):
    text = " ".join(map(str, parts))
    for value in sorted(_secrets, key=len, reverse=True):
        text = text.replace(value, "[redacted]")
    print(text)


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S%f")


def basic(user, password):
    remember(password)
    return "Basic " + remember(base64.b64encode(f"{user}:{password}".encode()).decode())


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
            report("Gitea HTTP", exc.code)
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
    name = "qf-merge-" + stamp()
    item = api(basic(USER, password), "POST", TOKENS,
               {"name": name, "scopes": ["write:repository"]})
    remember(item["sha1"])
    return {"name": name, "id": item["id"]}, item["sha1"]


OWNER = ("-o", "ci-qfgate", "-g", "ci-qfgate")


def exists(path):
    status = sudo("test", "-e", path, optional=True).returncode
    if status not in (0, 1):
        raise RuntimeError
    return status == 0


def read_state(name, default):
    path = STATE + "/" + name
    if not exists(path):
        return default
    return json.loads(sudo("cat", path).stdout)


def write_state(name, data):
    sudo("install", "-o", "root", "-g", "root", "-m", "0600", "/dev/stdin",
         STATE + "/" + name, data=json.dumps(data).encode())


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


def install(token):
    sudo("install", *OWNER, "-m", "0600", "/dev/stdin", STATE + "/token",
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
    if not canary and mode != "rollback":
        default = api(auth, "GET", root)["default_branch"]
        if default != "main":
            report(root, f"not applicable (default branch {default})")
            return None
    path = root + "/branch_protections/main"
    rule = api(auth, "GET", path, missing=True)
    if rule is None:
        report(root, "no main protection")
        if mode == "apply":
            raise RuntimeError
        return False
    users = rule.get("merge_whitelist_usernames") or []
    if mode == "rollback":
        wanted = {"merge_whitelist_usernames": [u for u in users if u != USER]}
    elif canary:
        wanted = {"merge_whitelist_usernames": list(dict.fromkeys(users + [USER]))}
    else:
        wanted = {"enable_merge_whitelist": True,
                  "merge_whitelist_usernames": list(dict.fromkeys(users + ["bill", USER]))}
        if critical(auth, root):
            wanted.update(required_approvals=max(1, rule["required_approvals"]),
                          approvals_whitelist_usernames=["bill"],
                          enable_approvals_whitelist=True)
    changes = {k: v for k, v in wanted.items() if rule.get(k) != v}
    if changes:
        report(root, "before", {k: rule.get(k) for k in changes}, "after", changes)
        if mode != "check":
            api(auth, "PATCH", path, changes)
    if mode == "apply":
        current = api(auth, "GET", path)
        users = current.get("merge_whitelist_usernames") or []
        valid = USER in users
        if not canary:
            valid &= current.get("enable_merge_whitelist") is True and "bill" in users
            if "required_approvals" in wanted:
                valid &= (current.get("required_approvals", 0) >= 1
                          and current.get("enable_approvals_whitelist") is True
                          and "bill" in (current.get("approvals_whitelist_usernames") or []))
        if not valid:
            report(root, "protection verification failed")
            raise RuntimeError
    return not changes


def probe(auth, token, filename):
    remember(token)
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
            report("PROTECTED-FILE PROBE MERGED: do not enable")
            raise RuntimeError
        if status not in (405, 409) or "protect" not in message.lower():
            report("probe inconclusive:", status, message)
            raise RuntimeError
    finally:
        try:
            if number is not None:
                path = root + f"/pulls/{number}"
                if api(auth, "GET", path)["merged"]:
                    report("PROTECTED-FILE PROBE MERGED: do not enable")
                    raise RuntimeError
                api(auth, "PATCH", path, {"state": "closed"})
        finally:
            api(auth, "DELETE", root + "/branches/" + branch, missing=True)


def disable():
    for unit in UNITS:
        if exists(SYSTEM + unit):
            if unit.endswith(".timer"):
                sudo("systemctl", "disable", "--now", unit)
            else:
                sudo("systemctl", "stop", unit)


def rollback(auth):
    failures = []

    def attempt(label, action, *args, **kwargs):
        try:
            return action(*args, **kwargs)
        except Exception:
            failures.append(label)

    for unit in UNITS:
        if attempt(unit, exists, SYSTEM + unit):
            args = ("disable", "--now") if unit.endswith(".timer") else ("stop",)
            attempt(unit, sudo, "systemctl", *args, unit)
    inventory = attempt("inventory", read_state, "inventory.json", None)
    if not inventory:
        failures.append("missing inventory")
        inventory = {"repos": attempt("repo list", repositories) or [], "canary": CANARY}
    repos = dict.fromkeys([*inventory["repos"], inventory["canary"]])
    for repo in repos:
        root = "/repos/" + repo
        attempt(repo + " protection", protection, auth, root, "rollback")
        attempt(repo + " access", api, auth, "DELETE", root + "/collaborators/" + USER,
                missing=True)
    records = attempt("token records", read_state, "tokens.json", []) or []
    names = inventory.get("tokens", [])
    recorded_ids = {t["id"] for t in records if t["name"] in names}
    listed = attempt("list tokens", managed_tokens, auth, recorded_ids)
    if listed is None:
        listed = [t for t in records if t["id"] in recorded_ids]
    for item in listed:
        attempt("revoke " + item["name"], revoke, auth, item)

    files = [SYSTEM + unit for unit in UNITS] + [
        STATE + "/" + name for name in ("token", "qf_merge.py", "qf-drift-repos.txt",
                                        "qf-gate-contexts.txt", "refused.json", "refused-at.json")]
    for path in files:
        attempt(path, sudo, "rm", "-f", path)
    attempt("reload", sudo, "systemctl", "daemon-reload")

    for repo in repos:
        root = "/repos/" + repo
        rule = attempt(repo + " verify rule", api, auth, "GET",
                       root + "/branch_protections/main", missing=True)
        if rule and USER in (rule.get("merge_whitelist_usernames") or []):
            failures.append(repo + " still whitelisted")
        if attempt(repo + " verify access", api, auth, "GET",
                   root + "/collaborators/" + USER, missing=True) is not None:
            failures.append(repo + " still collaborator")
    if attempt("verify tokens", managed_tokens, auth, recorded_ids):
        failures.append("tokens remain")
    for path in files:
        if attempt("verify " + path, exists, path):
            failures.append(path + " remains")
    for unit in UNITS:
        status = attempt("verify " + unit, sudo, "systemctl", "is-active", "--quiet",
                         unit, optional=True)
        if status and status.returncode not in (3, 4):
            failures.append(unit + " active or unverifiable")
    report("rollback failures", len(failures), *failures)
    return int(bool(failures))


def check_host():
    info = sudo("stat", "-c", "%U %a %F", STATE + "/token", optional=True)
    secure = info.stdout.strip() == b"ci-qfgate 600 regular file"
    active = sudo("systemctl", "is-active", "--quiet", UNITS[0], optional=True).returncode == 0
    report("token owner/mode valid", secure, "timer active", active)
    report(sudo("tail", "-n", "5", STATE + "/merge.log", optional=True).stdout.decode())
    return secure and active


def repositories():
    repos = []
    for line in (CONFIG / "qf-drift-repos.txt").read_text().splitlines():
        repo = line.partition("#")[0].strip()
        if repo:
            repos.append(repo if "/" in repo else "bill/" + repo)
    if not repos:
        raise ValueError
    return repos


def configure(auth, repos, mode):
    ok = True
    for repo in dict.fromkeys([*repos, CANARY]):
        root = "/repos/" + repo
        path = root + "/collaborators/" + USER
        if mode == "apply":
            api(auth, "PUT", path, {"permission": "write"})
        if mode == "check" or (repo == CANARY and mode == "apply"):
            access = api(auth, "GET", path + "/permission", missing=True)
            write = bool(access and access["permission"] == "write")
            report(repo, "write", write)
            if mode == "apply" and not write:
                raise RuntimeError
            ok &= write
        matches = protection(auth, root, mode)
        if mode == "check" and matches is not None:
            report(repo, "protection matches", matches)
            ok &= matches
    return ok


def execute(mode):
    auth = remember(authenticate())
    if mode == "rollback":
        return rollback(auth)
    existing = api(auth, "GET", "/users/" + USER, missing=True)
    if existing and existing["is_admin"] is not False:
        raise RuntimeError
    report(USER, "non-admin" if existing else "absent")
    repos = repositories()
    if mode == "check":
        ok = check_host() and bool(existing)
        return int(not (configure(auth, repos, mode) and ok))

    disable()
    sudo("install", "-d", *OWNER, "-m", "0700", STATE)
    records = read_state("tokens.json", [])
    inventory = read_state("inventory.json", {"repos": [], "canary": CANARY, "tokens": []})
    item, token = mint(auth, existing)
    try:
        records.append(item)
        write_state("tokens.json", records)
        inventory["repos"] = list(dict.fromkeys(inventory["repos"] + repos))
        inventory["tokens"].append(item["name"])
        write_state("inventory.json", inventory)
        install(token)
        if api("token " + token, "GET", "/user")["login"] != USER:
            raise RuntimeError
        for old in managed_tokens(auth):
            if old["id"] != item["id"]:
                revoke(auth, old)
        configure(auth, repos, mode)
        for filename in (".quality/qfmc-probe", ".gitea/workflows/qfmc-probe.yml"):
            probe(auth, token, filename)
        sudo("systemctl", "daemon-reload")
        sudo("systemctl", "enable", "--now", UNITS[0])
    except BaseException:
        try:
            disable()
        except Exception:
            report("could not confirm timer stopped")
        try:
            revoke(auth, item)
            report("revoked", item["name"])
        except Exception:
            report("revocation failed", item["name"])
        raise
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", nargs="?", default="apply", choices=["apply", "check", "rollback"])
    mode = parser.parse_args(argv).mode
    try:
        if pwd.getpwuid(os.getuid()).pw_name != "bill":
            raise RuntimeError
        return execute(mode)
    except Exception:
        report("QFMC operation failed")
        return 1
    finally:
        _secrets.clear()


if __name__ == "__main__":
    raise SystemExit(main())
