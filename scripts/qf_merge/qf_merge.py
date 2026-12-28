"""Merge eligible Gitea PRs from a pinned repository list."""
import base64
import datetime
import fcntl
import fnmatch
import functools
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

STATE = Path(os.getenv("QF_MERGE_STATE", "/var/lib/ci-qfgate/merge"))
TOKEN = Path(os.getenv("QF_MERGE_TOKEN", STATE / "token"))
REPOS = Path(os.getenv("QF_MERGE_REPOS", STATE / "qf-drift-repos.txt"))
CONTEXTS = Path(os.getenv("QF_MERGE_CONTEXTS", STATE / "qf-gate-contexts.txt"))
URL = os.getenv("GITEA_URL", "https://gitea.home.arpa").rstrip("/")
MAX_MERGES_PER_RUN = 3
# A repo with no required gate (2A, X3/X5 2026-12-18) merges only when every status on the head is success; a head
# with no status at all must sit this long first, so a just-opened PR can't beat its own CI.
QUIET_MINUTES = 15
# An open, unheld PR that has been mergeable and green this long without merging gets one log line a day (q172).
STUCK_SECONDS = 3 * 86400
# Longer than this without seeing a PR mergeable and green restarts its clock. A shorter blip doesn't: Gitea
# answers mergeable=false for a moment each time the base branch moves.
STUCK_GAP_SECONDS = 3600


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
            data = json.loads(raw)
            if isinstance(data, list) and response.headers.get("X-Total-Count"):
                data = {"rows": data, "total_count": response.headers["X-Total-Count"]}
            return response.code, data
        except ValueError:
            return response.code, {"message": raw.decode(errors="replace")}


def read_token(path=None):
    fd = os.open(path or TOKEN, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise ValueError
        value = stream.read().strip().decode("ascii")
        if not value or not value.isprintable():
            raise ValueError
        return value


def telegram(text):
    """Send William one message. regent-telegram holds "TOKEN CHAT", mode 600. Raises on failure."""
    credential, chat = read_token(STATE / "regent-telegram").split()
    req = urllib.request.Request(f"https://api.telegram.org/bot{credential}/sendMessage", method="POST",
        headers={"Content-Type": "application/json"}, data=json.dumps({"chat_id": chat, "text": text}).encode())
    with urllib.request.build_opener(NoRedirect).open(req, timeout=20) as response:
        if json.loads(response.read()).get("ok") is not True:
            raise RuntimeError


def key_approvals(log):
    """regent.py's waiting list, or None when it isn't installed. By path: python -I leaves this folder out."""
    path = Path(__file__).with_name("regent.py")
    if not path.exists():
        return None
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("regent", path)
    regent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(regent)
    return regent.Waiting(STATE, telegram, log)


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


def tier_of(text):
    """The tier a .quality/tier file declares: its first non-comment line, either `tier: tool` (the form every real
    file uses, 45 repos 12-18) or a bare `tool`. Only tool and sketch lower it; anything else is critical."""
    for line in text.splitlines():
        words = line.partition("#")[0].replace(":", " : ", 1).split()
        if words:
            if words[:2] == ["tier", ":"]:
                words = words[2:]
            if len(words) == 1 and words[0] in ("tool", "sketch"):
                return words[0]
            break
    return "critical"


def setup_branches():
    """{repo: branch} as qfmc last set it up and verified (root-owned). None without a file: qfmc has never written
    one, so every repo counts as main. An empty list is an unfinished apply: nothing may merge."""
    try:
        text = (STATE / "branches.json").read_text()
    except FileNotFoundError:
        return None
    data = json.loads(text)
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError
    return data


def tier(get, root, branch="main"):
    item = get(root + "/contents/.quality/tier?ref=" + urllib.parse.quote(branch), missing=True)
    if item:
        return tier_of(base64.b64decode(item["content"]).decode(errors="replace"))
    return "critical"


class CountMismatch(Exception):
    pass


def pages(get, path, key=None):
    page, count, total = 1, 0, None
    while True:
        result = get(path + ("&" if "?" in path else "?") + f"limit=50&page={page}")
        rows = result
        if isinstance(result, dict):
            rows = result[key or "rows"]
            if "total_count" in result:
                advertised = int(result["total_count"])
                if total is not None and total != advertised:
                    raise CountMismatch
                total = advertised
            # Gitea 28.4.0 answers a commit with no statuses as {"statuses": null, "total_count": 0}.
            if rows is None and total == 0:
                rows = []
        if not isinstance(rows, list):
            raise ValueError
        count += len(rows)
        if total is not None and (count > total or (not rows and count != total)):
            raise CountMismatch
        yield from rows
        # Without a total even the first short page may be server-capped.
        if not rows or count == total:
            return
        page += 1


def chronology(row, field):
    value = row.get(field)
    when = (datetime.datetime.fromisoformat(value.replace("Z", "+00:00")) if value
            else datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))
    if when.tzinfo is None:
        raise ValueError
    return when, int(row.get("id", 0))


def parked(pr):
    """Its author or William is keeping it open on purpose."""
    title = pr["title"].strip().lower()
    if pr.get("draft") or title.startswith(("wip:", "[wip]")):
        return "draft or WIP"
    # Any "[hold…]" opener holds, e.g. "[hold until qfx3]" (q129: #823 was titled that way and slipped past
    # startswith("[hold]")). The word boundary keeps "[holder]" mergeable.
    if re.match(r"\[hold\b[^\]]*\]", title) or any(
            label["name"].lower() == "hold" for label in pr.get("labels") or []):
        return "hold"


def head_statuses(get, root, sha):
    statuses = pages(get, root + f"/commits/{sha}/status", "statuses")
    latest = {}
    for row in sorted(statuses, key=lambda s: chronology(s, "created_at"),
                      reverse=True):
        latest.setdefault(row["context"], row["status"])
    return latest


def contexts(latest, patterns):
    """Why these statuses don't pass, or None. No status at all passes here; reason() adds the quiet period."""
    for pattern in patterns:
        matches = fnmatch.filter(latest, pattern)
        if not matches:
            return "missing context " + pattern
        if any(latest[name] != "success" for name in matches):
            return "failed context " + pattern
    if not patterns:
        for name in sorted(latest):
            if latest[name] != "success":
                return f"no required gates: {name} {latest[name]}"


def reason(pr, repo, level, patterns, get, default, statuses, keys=None):
    root = "/repos/" + repo
    head = pr["head"]
    sha = head["sha"]
    if pr["base"]["ref"] != default:
        return "non-default base"
    if (head.get("repo") or {}).get("full_name") != repo:
        return "fork"
    if why := parked(pr):
        return why
    if pr.get("mergeable") is not True:
        return "unmergeable"
    if not re.fullmatch("[0-9a-f]{40,64}", sha):
        return "invalid head"
    latest = statuses()
    if why := contexts(latest, patterns):
        return why
    if not patterns and not latest:
        quiet = datetime.timedelta(minutes=QUIET_MINUTES)
        now = datetime.datetime.now(datetime.timezone.utc)
        if not pr.get("updated_at") or now - chronology(pr, "updated_at")[0] < quiet:
            return "no required gates: quiet period"
    if level == "critical":
        reviews = sorted(pages(get, root + f"/pulls/{pr['number']}/reviews"),
                         key=lambda r: chronology(r, "submitted_at"))
        approved, asked = False, 0   # asked: when bill last requested changes
        for review in reviews:
            if review["user"]["login"] != "bill" or review.get("dismissed"):
                continue
            if review["state"] == "REQUEST_CHANGES":
                approved = False
                # No date, or Gitea's year 1 for "none": later than any signature.
                when = chronology(review, "submitted_at")[0].timestamp()
                asked = max(asked, when if when > 0 else float("inf"))
            elif review["state"] == "APPROVED" and review["commit_id"] == sha:
                approved = True
        if not approved:
            if not keys:
                return "bill approval required"
            try:
                return keys.why_not(pr, repo, default, [review.get("body") for review in reviews], asked)
            except Exception as error:   # a fault here may only ever cost the key path
                return f"bill approval required (key check failed: {type(error).__name__})"


class Refusals:
    def __init__(self):
        self.path = STATE / "refused.json"
        self.times = STATE / "refused-at.json"
        self.heads = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.at = json.loads(self.times.read_text()) if self.times.exists() else {}

    def update(self, key, sha=None):
        if sha:
            self.heads[key] = sha
            self.at[key] = time.time()
        else:
            self.heads.pop(key, None)
            self.at.pop(key, None)
        for path, data in ((self.path, self.heads), (self.times, self.at)):
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            tmp.replace(path)

    def active(self, key, sha):
        if key in self.heads:
            if self.heads[key] == sha and time.time() < self.at.get(key, 0) + 86400:
                return True
            self.update(key)
        return False


class Stuck:
    """Since when each skipped PR has been seen mergeable and green. Only ever logs: no fault here may stop a merge."""

    def __init__(self):
        self.path = STATE / "stuck.json"
        self.seen = {}
        try:
            rows = list(json.loads(self.path.read_text()).items())
        except Exception:   # absent or damaged: start counting again
            rows = []
        now = time.time()
        for key, row in rows:
            try:
                entry = {"sha": str(row["sha"]), **{f: float(row[f]) for f in ("since", "seen", "logged")}}
            except Exception:   # one damaged record restarts only its own clock
                continue
            if all(0 <= entry[f] <= now for f in ("since", "seen", "logged")):   # false for NaN too
                self.seen[key] = entry

    def check(self, key, pr, patterns, statuses):
        """True when this PR's daily line is due. statuses() is the run's one fetch for this head."""
        sha = pr["head"]["sha"]
        if key in self.seen and self.seen[key]["sha"] != sha:
            del self.seen[key]   # at once, green or not: the old head coming back starts over too
        if (parked(pr) or pr.get("mergeable") is not True or not re.fullmatch("[0-9a-f]{40,64}", sha)
                or contexts(statuses(), patterns)):
            return False
        now = time.time()
        entry = self.seen.get(key)
        if not entry or now - entry["seen"] > STUCK_GAP_SECONDS:
            entry = self.seen[key] = {"sha": sha, "since": now, "logged": 0.0}
        entry["seen"] = now
        if now - entry["since"] < STUCK_SECONDS or now - entry["logged"] < 86400:
            return False
        entry["logged"] = now
        return True

    def save(self):
        now = time.time()
        data = {k: v for k, v in self.seen.items() if now - v["seen"] <= STUCK_GAP_SECONDS}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(self.path)


def run(token, repos, gates, log, branches=None):
    def get(path, missing=False):
        code, data = http(token, "GET", path)
        if missing and code == 404:
            return None
        if not 200 <= code < 300:
            raise RuntimeError
        return data

    refused = Refusals()
    stuck = Stuck()
    try:
        keys = key_approvals(log)
    except Exception as error:
        keys = None
        log(f"approvals by key are off: {type(error).__name__}")
    merged_repos = set()
    attempts = errors = 0
    for repo in repos:
        root = "/repos/" + repo
        prefix = repo + "#- - -"
        try:
            default = get(root)["default_branch"]
            # The Branch object, not /branch_protections/<name>: that one needs repo admin, and qf-merger has write
            # only (403 on real Gitea 28.4.0, tests/test_qf_merge_real_gitea.py). Branch carries the same fields.
            rule = get(root + "/branches/" + urllib.parse.quote(default), missing=True) or {}
            blocked = ""
            if not rule.get("protected"):
                blocked = f"no {default} protection"
                log(f"{prefix} skip {blocked}")
            elif default != ("main" if branches is None else branches.get(repo)):
                # qf-merger can write to every governed repo, so a protected branch without a merge whitelist would
                # let it merge. Only qfmc adds that whitelist: no branch it hasn't set up, and none it set up before
                # the default moved.
                blocked = f"default branch {default} not set up by qfmc"
            patterns = list(rule.get("status_check_contexts") or []) if rule.get("enable_status_check") else []
            patterns = list(dict.fromkeys([*patterns, *(gates.get(repo) or ())]))
            level = "critical" if blocked else tier(get, root, default)
            # Snapshot before merging so closing PRs cannot shift page boundaries.
            pulls = list(pages(get, root + "/pulls?state=open"))
            seen = set()
            for pr in pulls:
                prefix = repo + "#- - -"
                try:
                    number = int(pr["number"])
                    if number in seen:
                        continue
                    seen.add(number)
                    sha = pr["head"]["sha"]
                    prefix = f"{repo}#{number} {sha[:12]} {level}"
                    key = f"{repo}#{number}"
                    # One fetch per PR, shared by the gate check and the stuck check.
                    statuses = functools.cache(functools.partial(head_statuses, get, root, sha))
                    if blocked:
                        why = blocked
                    elif repo in merged_repos:
                        why = f"{default} moved, retry next run"
                    elif refused.active(key, sha):
                        why = "cooldown"
                    elif attempts >= MAX_MERGES_PER_RUN:
                        why = "merge limit reached"
                    else:
                        why = reason(pr, repo, level, patterns, get, default, statuses, keys)
                    if why:
                        if rule.get("protected"):   # else one line for the whole repo, above
                            log(f"{prefix} skip {why}")
                        try:
                            if stuck.check(key, pr, patterns, statuses):
                                if why == "cooldown":
                                    why += " (Gitea refused this head: see its refused line)"
                                log(f"{prefix} stuck: mergeable and green for {STUCK_SECONDS // 86400} days, "
                                    f"skip {why}")
                        except Exception:
                            log(prefix + " stuck check failed")
                        continue
                    attempts += 1
                    code, data = http(token, "POST", root + f"/pulls/{number}/merge",
                                      {"Do": "merge", "head_commit_id": sha,
                                       "delete_branch_after_merge": False})
                    if 200 <= code < 300:
                        merged_repos.add(repo)
                        log(prefix + " merged gates passed")
                    else:
                        message = data.get("message", "") if isinstance(data, dict) else ""
                        log(f"{prefix} refused {code} {message}")
                        refused.update(key, sha)
                        if code not in (405, 409):
                            errors = 1
                except CountMismatch:
                    log(prefix + " skip inconsistent total_count")
                    errors = 1
                except Exception:
                    log(prefix + " error unexpected API failure")
                    errors = 1
        except CountMismatch:
            log(prefix + " skip inconsistent total_count")
            errors = 1
        except Exception:
            log(prefix + " error unexpected API failure")
            errors = 1
    try:
        stuck.save()
    except OSError:
        log("stuck.json not saved")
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
            return run(token, *configuration(), log, setup_branches())
    except (OSError, ValueError):
        print("configuration or token error")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
