"""One browser login for the bill-owned Gitea inventory. Run via ~/qfonboard."""
from datetime import datetime, timezone
from functools import partial
import getpass
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import pwd
import re
import signal
import sys
import tempfile
import tomllib
import warnings
from urllib.parse import quote, urlsplit

CONFIG = "config/qf-onboard.toml"
RULES = "/branch_protections"
ARCHIVE = {"archived": True}


def gitea_base(url):
    base = urlsplit(url)
    if base.scheme != "https" or not base.hostname:
        raise ValueError("Gitea requires HTTPS")
    return url.rstrip("/")


def probe(url, token, method, path, body=None):
    # No redirects, credentials in headers only.
    base = urlsplit(gitea_base(url))
    connection = HTTPSConnection(base.netloc, timeout=20)
    try:
        connection.request(method, base.path + "/api/v1" + path, body, {
            "Authorization": "token " + token, "Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read(8192)
    finally:
        connection.close()


def verifies(url, token):
    if not token or not token.isascii() or not token.isalnum():
        return False
    if probe(url, token, "GET", "/user/repos?limit=50&page=1")[0] != 200:
        return False
    # Gitea checks scopes before binding. Truncated JSON cannot define a rule
    # even for an admin with write access. Require the complete granted scope list.
    status, data = probe(url, token, "POST", "/repos/bill/Uncle-J-s-Refinery" + RULES, b"{")
    if status != 403:
        return False
    try:
        message = json.loads(data)["message"]
    except (ValueError, KeyError, TypeError):
        return False
    match = re.search(r"required=\[write:repository\], token scope=(.+)$", str(message))
    return bool(match and set(match[1].split(",")) == {"read:user", "read:repository"})


def ensure_drift_token(config, url):
    path = Path(config["drift_token"]).expanduser()
    if path.is_symlink():
        raise ValueError("unexpected drift token symlink")
    if path.exists():
        path.chmod(0o600)
        if verifies(url, path.read_text().strip()):
            return
    print(f"William, create qf-drift-ro as bill at {gitea_base(url)}/user/settings/applications "
          "with only read:user and read:repository (include private repositories).", flush=True)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        token = getpass.getpass("Paste qf-drift-ro: ").strip()
    if not verifies(url, token):
        sys.exit("Cannot verify read-only scopes. Nothing saved. Revoke the rejected token.")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / "token"
        with temporary.open("w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(token + "\n")
        os.replace(temporary, path)


def classify(api, drift, repo, listed, config):
    name = repo["name"]
    root = "/repos/bill/" + name
    if drift.exempt(repo, config):
        return "exempt", []
    if name.casefold() not in listed:
        approved = name in config.get("archive", [])
        try:
            label = drift.dormancy(lambda path: api("GET", path), root, config["cutoff"])
        except Exception:
            if approved:
                return "archive skipped (history unavailable)", []
            raise
        if approved:
            if not label:
                return "archive skipped (recent commit)", []
            return label, [("PATCH", root, ARCHIVE, {"archived": False})]
        if label:
            return "dormant candidate (not archived; add to config archive list)", []
    branch = repo["default_branch"]
    if not branch or branch in (".", ".."):
        raise ValueError("invalid default branch")
    path = root + RULES + "/" + quote(branch, safe="")
    rule = api("GET", path, missing=True)
    changes = drift.protection_changes(name, rule or {})
    steps = []
    after_protection = []
    for user in config["collaborators"]:
        target = root + "/collaborators/" + quote(user, safe="")
        access = api("GET", target + "/permission", missing=True)
        if not access or access["permission"] not in drift.WRITE_PERMISSIONS:
            # Gitea requires merge-whitelisted users to have write access first.
            grants = after_protection if user.casefold() == "agent-bot" else steps
            grants.append(("PUT", target, {"permission": "write"}, access or {}))
    if rule is None:
        steps.append(("POST", root + RULES, dict(changes, rule_name=branch), {}))
    elif changes:
        steps.append(("PATCH", path, changes, rule))
    steps.extend(after_protection)
    return ("needs-onboard" if steps else "governed"), steps


def save_manifest(path, tiers):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(tiers, stream, indent=2, sort_keys=True)
        stream.write("\n")
    os.replace(stream.name, path)


def run(mode, api, drift, config, listed, state):
    if mode not in ("plan", "apply"):
        raise ValueError("invalid mode")
    if not {config["default_tier"], *config["tiers"].values()} <= {"sketch", "tool", "critical"}:
        raise ValueError("unknown tier")
    cutoff = config["cutoff"]
    if not isinstance(cutoff, datetime) or not cutoff.tzinfo or cutoff >= datetime.now(timezone.utc):
        raise ValueError("expected a past cutoff with timezone")
    manifest = state / "qfonboard-tiers.json"
    previous = json.loads(manifest.read_text()) if mode == "apply" and manifest.exists() else {}
    tiers = previous["tiers"] if isinstance(previous.get("tiers"), dict) else previous
    listed = {name.casefold() for name in listed}
    pending = {name for name in previous.get("drift_list_add", []) if name.casefold() not in listed}
    approved = config.get("archive", [])
    if not isinstance(approved, list) or not all(isinstance(name, str) for name in approved):
        raise ValueError("expected archive name list")
    counts = dict.fromkeys(("governed", "needs-onboard", "dormant", "exempt"), 0)
    archive = []
    done = []
    current = "inventory"

    def journal(*parts):
        print(*parts, flush=True)
        if mode == "apply":
            with (state / "qfonboard.jsonl").open("a") as stream:
                stream.write(json.dumps([datetime.now(timezone.utc).isoformat(), *parts]) + "\n")
                stream.flush()
                os.fsync(stream.fileno())

    try:
        repos = list(drift.owned(lambda path: api("GET", path)))
        if not repos:
            raise ValueError("no bill repositories visible")
        checked = {}
        for repo in repos:
            current = repo["name"]
            if current in approved and current.casefold() not in listed:
                checked[current] = classify(api, drift, repo, listed, config)
                if checked[current][1]:
                    archive.append(current)
        if mode == "apply":
            print("Archive:", ", ".join(sorted(archive)) or "(none)", flush=True)
        for repo in repos:
            current = repo["name"]
            kind, steps = checked.get(current) or classify(api, drift, repo, listed, config)
            journal(current, repo["default_branch"], kind)
            category = "skipped" if kind.startswith("archive skipped") else kind.split()[0]
            counts[category] = counts.get(category, 0) + 1
            enqueue = kind in ("needs-onboard", "governed") and current.casefold() not in listed
            if enqueue:
                tier = config["tiers"].get(current, config["default_tier"])
                journal(current, "tier PR", tier)
            for method, path, body, before in steps:
                keys = list(body)
                if method == "PATCH" and "enable_push" in body:
                    keys.extend(("enable_push_whitelist", "push_whitelist_deploy_keys",
                                 "push_whitelist_usernames"))
                journal(current, method, path, body, "previous", {key: before.get(key) for key in keys})
                if mode == "plan":
                    continue
                api(method, path, body)
                journal(current, "sent", method, path)
                if body == ARCHIVE:
                    valid = api("GET", path)["archived"] is True
                elif method == "PUT":
                    valid = api("GET", path + "/permission")["permission"] == "write"
                else:
                    target = path + "/" + quote(body["rule_name"], safe="") if method == "POST" else path
                    actual = api("GET", target)
                    valid = not drift.protection_changes(current, actual)
                    for key in ("protected_file_patterns", "merge_whitelist_usernames"):
                        valid &= drift.set_value(key, before.get(key)) <= drift.set_value(key, actual.get(key))
                if not valid:
                    raise RuntimeError("readback mismatch")
                journal(current, "verified", path)
            if enqueue and mode == "apply":
                tiers[current] = tier
                pending.add(current)
                save_manifest(manifest, {"tiers": tiers, "drift_list_add": sorted(pending)})
                journal(current, "manifest", tier)
            if steps and mode == "apply":
                done.append(current)
                journal(current, "done")
        if mode == "plan":
            print("Summary:", *(f"{key}={value}" for key, value in counts.items()))
            print("Archive:", ", ".join(sorted(archive)) or "(none)")
        else:
            save_manifest(manifest, {"tiers": tiers, "drift_list_add": sorted(pending)})
    except (Exception, KeyboardInterrupt):
        print("Stopped at", current, "completed", done, flush=True)
        raise


def main(mode, pinned):
    if pwd.getpwuid(os.getuid()).pw_name != "bill" or mode not in ("apply", "plan"):
        sys.exit("run as bill with plan or apply")
    root = Path(__file__).resolve().parents[2]
    rel = "scripts/qf_bg/qfbg.py"
    bg = {"__name__": "qfbg", "__file__": str(root / rel)}
    exec(compile(pinned[rel], bg["__file__"], "exec"), bg)
    bg["no_dump"]()
    lock = bg["run_lock"]()  # Serialize with break-glass protection changes too.
    if lock is None:
        sys.exit("qfbg or qfonboard already running")
    q = bg["load"]("qfmc", bg["QFMC"], pinned, root)
    drift = bg["load"]("qf_drift_audit", "scripts/qf_drift_audit.py", pinned, root)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, bg["interrupt"])
    try:
        q.use_pinned(pinned, root)
        config = tomllib.loads(q.pinned(CONFIG).decode())
        listed = {name.removeprefix("bill/") for name in q.repositories()}
        session = q.authenticate()
        q.verify_admin(session)
        if mode == "apply":
            ensure_drift_token(config, q.URL)
        run(mode, partial(q.api, session.auth), drift, config, listed, bg["lock_path"]().parent)
    except (Exception, KeyboardInterrupt) as error:
        fixed = isinstance(error, q.ApplyError) or type(error).__name__ == "LoginError"
        q.report("qfonboard failed", type(error).__name__, str(error) if fixed else "")
        return 1
    finally:
        q._secrets.clear()
        lock.close()
    return 0


if __name__ == "__main__":
    if not isinstance(globals().get("PINNED"), dict) or len(sys.argv) != 2:
        sys.exit("run through the pinned ~/qfonboard wrapper")
    sys.exit(main(sys.argv[1], PINNED))
