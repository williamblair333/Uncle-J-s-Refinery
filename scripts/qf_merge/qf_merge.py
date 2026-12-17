"""Merge eligible Gitea PRs from a pinned repository list."""
import base64
import datetime
import fcntl
import fnmatch
import json
import os
from pathlib import Path
import re
import stat
import urllib.error
import urllib.request

STATE = Path(os.getenv("QF_MERGE_STATE", "/var/lib/ci-qfgate/merge"))
TOKEN = Path(os.getenv("QF_MERGE_TOKEN", STATE / "token"))
REPOS = Path(os.getenv("QF_MERGE_REPOS", STATE / "qf-drift-repos.txt"))
CONTEXTS = Path(os.getenv("QF_MERGE_CONTEXTS", STATE / "qf-gate-contexts.txt"))
URL = os.getenv("GITEA_URL", "http://10.0.0.100:3000").rstrip("/")
MAX_MERGES_PER_RUN = 3


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def http(token, method, path, body=None):
    req = urllib.request.Request(URL + "/api/v1" + path, method=method,
        headers={"Authorization": "token " + token, "Content-Type": "application/json"},
        data=json.dumps(body).encode() if body is not None else None)
    try:
        response = urllib.request.build_opener(NoRedirect).open(req, timeout=20)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read()
        try:
            return response.code, json.loads(raw)
        except ValueError:
            return response.code, {"message": raw.decode(errors="replace")}


def read_token():
    fd = os.open(TOKEN, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise ValueError
        value = stream.read().strip().decode("ascii")
        if not value or not value.isprintable():
            raise ValueError
        return value


def lines(path):
    for line in path.read_text().splitlines():
        value = line.partition("#")[0].strip()
        if value:
            yield value


def configuration():
    repos = dict.fromkeys(r if "/" in r else "bill/" + r for r in lines(REPOS))
    gates = {}
    for line in lines(CONTEXTS):
        repo, pattern = line.split("\t", 1)
        gates.setdefault(repo, []).append(pattern.strip())
    if not repos or any(not re.fullmatch(r"[\w.-]+/[\w.-]+", r)
                        or set(r.split("/")) & {".", ".."} for r in repos):
        raise ValueError
    return repos, gates


def tier(get, root):
    item = get(root + "/contents/.quality/tier?ref=main", missing=True)
    if item:
        for line in base64.b64decode(item["content"]).decode(errors="replace").splitlines():
            words = line.partition("#")[0].split()
            if words:
                if words[0] in ("tool", "sketch"):
                    return words[0]
                break
    return "critical"


def pages(get, path, key=None):
    page = 1
    while True:
        result = get(path + ("&" if "?" in path else "?") + f"limit=50&page={page}")
        rows = result[key] if key else result
        if not rows:
            return
        yield from rows
        if key and page * 50 >= result.get("total_count", float("inf")):
            return
        page += 1


def reason(pr, repo, level, patterns, get):
    root = "/repos/" + repo
    head = pr["head"]
    sha = head["sha"]
    title = pr["title"].strip().lower()
    if pr["base"]["ref"] != "main":
        return "non-main base"
    if (head.get("repo") or {}).get("full_name") != repo:
        return "fork"
    if pr.get("draft") or title.startswith(("wip:", "[wip]")):
        return "draft or WIP"
    if title.startswith("[hold]") or any(
            label["name"].lower() == "hold" for label in pr.get("labels") or []):
        return "hold"
    if pr.get("mergeable") is not True:
        return "unmergeable"
    if not re.fullmatch("[0-9a-f]{40,64}", sha):
        return "invalid head"
    statuses = pages(get, root + f"/commits/{sha}/status", "statuses")
    latest = {}
    for row in sorted(statuses, key=lambda s: (s.get("created_at", ""), s.get("id", 0)),
                      reverse=True):
        latest.setdefault(row["context"], row["status"])
    for pattern in patterns:
        matches = fnmatch.filter(latest, pattern)
        if not matches:
            return "missing context " + pattern
        if any(latest[name] != "success" for name in matches):
            return "failed context " + pattern
    if level == "critical":
        reviews = pages(get, root + f"/pulls/{pr['number']}/reviews")
        approved = False
        for review in sorted(reviews, key=lambda r: (r.get("submitted_at", ""), r["id"])):
            if review["user"]["login"] != "bill" or review.get("dismissed"):
                continue
            if review["state"] == "REQUEST_CHANGES":
                approved = False
            elif review["state"] == "APPROVED" and review["commit_id"] == sha:
                approved = True
        if not approved:
            return "bill approval required"


def run(token, repos, gates, log):
    def get(path, missing=False):
        code, data = http(token, "GET", path)
        if missing and code == 404:
            return None
        if not 200 <= code < 300:
            raise RuntimeError
        return data

    attempts = errors = 0
    for repo in repos:
        root = "/repos/" + repo
        prefix = repo + "#- - -"
        try:
            if repo not in gates:
                log(prefix + " skip no required contexts configured")
                continue
            default = get(root)["default_branch"]
            level = tier(get, root) if default == "main" else "critical"
            # Snapshot before merging so closing PRs cannot shift page boundaries.
            pulls = list(pages(get, root + "/pulls?state=open"))
            seen = set()
            for pr in pulls:
                number = int(pr["number"])
                if number in seen:
                    continue
                seen.add(number)
                sha = pr["head"]["sha"]
                prefix = f"{repo}#{number} {sha[:12]} {level}"
                if default != "main":
                    why = "non-main default"
                elif attempts >= MAX_MERGES_PER_RUN:
                    why = "merge limit reached"
                else:
                    why = reason(pr, repo, level, gates[repo], get)
                if why:
                    log(f"{prefix} skip {why}")
                    continue
                attempts += 1
                code, data = http(token, "POST", root + f"/pulls/{number}/merge",
                                  {"Do": "merge", "head_commit_id": sha,
                                   "delete_branch_after_merge": False})
                if 200 <= code < 300:
                    log(prefix + " merged gates passed")
                else:
                    message = data.get("message", "") if isinstance(data, dict) else ""
                    log(f"{prefix} refused {code} {message}")
                    if code not in (405, 409):
                        errors = 1
        except Exception:
            log(prefix + " error unexpected API failure")
            errors = 1
    return errors


def main():
    token = ""

    def log(message):
        if token:
            message = message.replace(token, "[redacted]")
        line = datetime.datetime.now(datetime.timezone.utc).isoformat() + " " + " ".join(message.splitlines())
        print(line, flush=True)
        with (STATE / "merge.log").open("a") as stream:
            print(line, file=stream)

    try:
        if os.path.lexists(STATE / "STOP"):
            log("STOP file present")
            return 0
        token = read_token()
        with (STATE / "lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log("previous run still active")
                return 0
            return run(token, *configuration(), log)
    except (OSError, ValueError):
        print("configuration or token error")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
