"""Audit Gitea branch protections and runner inventory against a baseline, and check vendored gates and push mirrors."""

import argparse
from base64 import b64decode
from collections import deque
from datetime import datetime
import hashlib
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import tomllib
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "state/qf-drift-audit.log"
REFINERY = "Uncle-J-s-Refinery"
REQUIRED_PATTERNS = {".gitea/workflows/**", ".github/workflows/**", ".quality/**"}
TARGETS = ("main", "master", "trunk")
WRITE_PERMISSIONS = ("write", "admin", "owner")
SET_KEYS = {"status_check_contexts", "merge_whitelist_usernames", "protected_file_patterns"}
DEFAULT_VALUES = (False, None, "", [], 0)
RUNNERS_CMD = [
    "docker", "exec", "-u", "git", "gitea", "sqlite3", "-readonly", "-cmd",
    ".timeout 10000", "/data/gitea/gitea.db",
    "select id, name, owner_id, repo_id, agent_labels from action_runner "
    "where deleted is null order by id;",
]


class AuditError(Exception):
    """A reportable error whose message contains no raw source data."""


class GiteaHTTPError(AuditError):
    def __init__(self, section, code):
        super().__init__(f"{section}: HTTP {code}")
        self.code = code


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Keep the Authorization header scoped to the configured endpoint.
        return None


def set_value(key, value):
    if key == "protected_file_patterns":
        return {pattern.strip() for pattern in (value or "").split(";") if pattern.strip()}
    return set(value or [])


def rule_name(rule):
    return rule.get("rule_name") or rule["branch_name"]


def parse_rules(rules):
    if not isinstance(rules, list):
        raise ValueError
    by_name = {}
    for rule in rules:
        name = rule_name(rule)
        if not isinstance(name, str) or not name or name in by_name:
            raise ValueError
        for key in SET_KEYS & rule.keys():
            value = rule[key]
            expected = str if key == "protected_file_patterns" else list
            if value is not None and not isinstance(value, expected):
                raise ValueError
            if isinstance(value, list) and not all(isinstance(item, str) for item in value):
                raise ValueError
        by_name[name] = {
            key: value for key, value in rule.items() if key not in {"created_at", "updated_at"}
        }
    return dict(sorted(by_name.items()))


def gitea_json(repo, path, token, section):
    base = (os.environ.get("QF_DRIFT_GITEA") or "https://gitea.home.arpa").rstrip("/")
    owner, name = repo.split("/", 1)
    qualified = f"{quote(owner, safe='')}/{quote(name, safe='')}"
    endpoint = f"{base}/api/v1/repos/{qualified}" + (f"/{path}" if path else "")
    return read_json(endpoint, token, section)


def read_json(endpoint, token, section):
    try:
        req = Request(endpoint, headers={"Authorization": f"token {token}"}, method="GET")
        with build_opener(NoRedirect()).open(req, timeout=20) as response:
            return json.load(response)
    except HTTPError as error:
        error.close()
        raise GiteaHTTPError(section, error.code) from None
    except (OSError, HTTPException, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        raise AuditError(section) from None


def default_owner():
    return os.environ.get("QF_DRIFT_OWNER") or "bill"


def pages(get, path):
    page = 1
    seen = set()
    while True:
        rows = get(f"{path}?limit=50&page={page}")
        if not isinstance(rows, list):
            raise ValueError("invalid inventory")
        if not rows:
            return
        for row in rows:
            key = row.get("full_name") or row["name"]
            if key in seen:
                raise ValueError("duplicate inventory entry")
            seen.add(key)
            yield row
        page += 1


def owned(get, owner="bill"):
    for repo in pages(get, "/user/repos"):
        if repo["owner"]["login"] == owner:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", repo["name"]) or repo["name"] in (".", ".."):
                raise ValueError("unsafe repo name")
            yield repo


def dormancy(get, root, cutoff):
    # Check history, including non-default branches. Never infer inactivity from updated_at.
    since = quote(cutoff.isoformat(), safe="")
    label = "dormant (empty)"
    for branch in pages(get, root + "/branches"):
        label = "dormant"
        sha = quote(branch["commit"]["id"], safe="")
        commits = get(f"{root}/commits?sha={sha}&since={since}&limit=1")
        if not isinstance(commits, list):
            raise ValueError("invalid commit response")
        if commits:
            return None
    return label


def inventory_get(token, path):
    base = (os.environ.get("QF_DRIFT_GITEA") or "https://gitea.home.arpa").rstrip("/")
    return read_json(base + "/api/v1" + path, token, "repo inventory")


def inventory(token):
    return owned(lambda path: inventory_get(token, path), default_owner())


def exempt(repo, config):
    return repo["name"] in config["exempt"] or any(repo.get(k) for k in ("archived", "mirror", "fork"))


def push_whitelist_changes(rule):
    changes = {}
    users = rule.get("push_whitelist_usernames") or []
    allowed = [user for user in users if user.casefold() != "agent-bot"]
    if allowed != users:
        changes["push_whitelist_usernames"] = allowed
    if rule.get("push_whitelist_teams"):
        changes["push_whitelist_teams"] = []
    if rule.get("push_whitelist_deploy_keys"):
        changes["push_whitelist_deploy_keys"] = False
    return changes


def protection_changes(name, rule):
    key = "protected_file_patterns"
    patterns = set_value(key, rule.get(key))
    needed = REQUIRED_PATTERNS | ({"docs/quality-framework/**"} if name == REFINERY else set())
    wanted = dict(enable_push=False, enable_force_push=False, block_admin_merge_override=True,
                  enable_merge_whitelist=True)
    if rule.get("enable_push") and rule.get("enable_push_whitelist"):
        del wanted["enable_push"]
    wanted.update(push_whitelist_changes(rule))
    if needed - patterns:
        wanted[key] = ";".join(sorted(patterns | needed))
    users = rule.get("merge_whitelist_usernames") or []
    wanted["merge_whitelist_usernames"] = list(dict.fromkeys(users + ["bill", "qf-merger"]))
    return {k: v for k, v in wanted.items() if rule.get(k) != v}


def protected_rule(rules, branch):
    for name in ((branch,) if branch else TARGETS):
        rule = rules.get(name) or next(
            (rule for rule in rules.values() if rule.get("branch_name") == name), None)
        if rule is not None:
            return name, rule
    return branch or TARGETS[0], None


def discovery(live, token, info=None, defaults=None):
    try:
        manifest = state_dir() / "qfonboard-tiers.json"
        pending = json.loads(manifest.read_text()).get("drift_list_add", []) if manifest.exists() else []
        if not isinstance(pending, list) or not all(isinstance(name, str) for name in pending):
            raise ValueError
        pending = {name.casefold() for name in pending}
    except (OSError, ValueError, AttributeError):
        yield "qfonboard manifest unreadable"
        pending = []
    try:
        config = tomllib.loads((ROOT / "config/qf-onboard.toml").read_text())
        live = {name.casefold(): rules for name, rules in live.items()}
        for repo in inventory(token):
            if exempt(repo, config):
                continue
            name = repo["name"]
            key = name.casefold()
            branch = repo.get("default_branch")
            if defaults is not None:
                defaults[key] = branch
            if key in live:
                section = f"{name} agent-bot permission unreadable"
                try:
                    access = gitea_json(f"{default_owner()}/{name}", "collaborators/agent-bot/permission",
                                        token, section)
                    if access["permission"] not in WRITE_PERMISSIONS:
                        yield f"AGENT CANNOT PUSH: {name}"
                except GiteaHTTPError as error:
                    yield f"AGENT CANNOT PUSH: {name}" if error.code == 404 else str(error)
                except (AuditError, KeyError, TypeError):
                    yield section
            waiting = key not in live and key in pending
            try:
                rules = live_rules(name, token) if waiting else live.get(key, {})
            except AuditError:
                yield f"{name} protections unreadable"
                continue
            _, rule = protected_rule(rules, branch)
            if protection_changes(name, rule or {}):
                if key not in live and name not in config.get("archive", []):
                    root = f"/repos/{default_owner()}/{name}"
                    if dormancy(lambda path: inventory_get(token, path), root, config["cutoff"]):
                        yield (f"DORMANT REPO NOT GOVERNED: {name} — add to archive list "
                               "in config/qf-onboard.toml or exempt it")
                        continue
                yield f"NEW REPO NOT GOVERNED: {name} — run bash ~/qfonboard apply"
            elif waiting and info is not None:
                info.append(f"INFO: {name} pending list PR")
    except (AuditError, OSError, ValueError, KeyError, TypeError, AttributeError):
        yield "repo discovery failed: check inventory access and qf-onboard.toml"


def live_rules(repo, token):
    section = f"{repo} protections unreadable"
    try:
        return parse_rules(gitea_json(f"{default_owner()}/{repo}", "branch_protections",
                                      token, section))
    except (ValueError, TypeError, AttributeError, KeyError):
        raise AuditError(section) from None


def gate_files(repo, subpath, token):
    section = f"{repo} main gate files unreadable"
    files = {}
    tree_path = "git/trees/main?recursive=1"
    prefix = subpath + "/"
    page = 1
    tree_sha = None
    try:
        while True:
            path = tree_path if page == 1 else f"{tree_path}&page={page}"
            tree = gitea_json(repo, path, token, section)
            if page == 1:
                tree_sha = tree.get("sha")
            elif tree["sha"] != tree_sha or tree["page"] != page:
                raise ValueError
            entries = tree["tree"]
            truncated = tree["truncated"]
            if not isinstance(entries, list) or type(truncated) is not bool:
                raise ValueError
            if truncated and (not entries or not tree_sha):
                raise ValueError
            for entry in entries:
                path = entry["path"]
                if not path.startswith(prefix) or entry["type"] == "tree":
                    continue
                relative = path[len(prefix):]
                if entry["type"] != "blob" or relative in files:
                    raise ValueError
                blob_sha = quote(entry["sha"], safe="")
                blob = gitea_json(repo, f"git/blobs/{blob_sha}", token, section)
                if blob["encoding"] != "base64":
                    raise ValueError
                mode = entry["mode"]
                if mode not in {"100644", "100755", "120000"}:
                    raise ValueError
                files[relative] = (mode, b64decode("".join(blob["content"].split()), validate=True))
            if not truncated:
                return files
            page += 1
    except (TypeError, ValueError, AttributeError, KeyError):
        raise AuditError(section) from None


def gate_digest(files):
    digest = sha256()
    for path, (mode, content) in sorted(files.items()):
        for value in (path.encode("utf-8"), mode.encode("ascii"), content):
            digest.update(len(value).to_bytes(8, "big"))
            digest.update(value)
    return digest.digest()


def compare_vendored(governed, vendored, token):
    targets = governed | dict(vendored)
    findings, info = [], []
    if not targets:
        return findings, info
    source_repo = f"{default_owner()}/{REFINERY}"
    source = gate_files(source_repo, "docs/quality-framework/gates", token)
    if not source:
        raise AuditError(f"{source_repo} main: source gate files missing")
    source_digest = gate_digest(source)
    for repo, subpath in targets.items():
        files = gate_files(repo, subpath, token)
        if not files and repo not in governed:
            info.append(f"{repo} main: not vendored yet")
            continue
        if gate_digest(files) == source_digest:
            continue
        changed = []
        for path in sorted(files.keys() & source.keys()):
            if files[path] == source[path]:
                continue
            source_mode, _ = source[path]
            vendored_mode, _ = files[path]
            detail = f"{path} (mode {source_mode} -> {vendored_mode})" if source_mode != vendored_mode else path
            changed.append(detail)
        differences = {
            "added": files.keys() - source.keys(),
            "removed": source.keys() - files.keys(),
            "changed": changed,
        }
        details = "; ".join(f"{kind}: {', '.join(sorted(paths))}"
                            for kind, paths in differences.items() if paths)
        findings.append(f"{repo} main: vendored gate mismatch ({details})")
    return findings, info


def live_runners():
    override = os.environ.get("QF_DRIFT_RUNNERS_CMD")
    env = os.environ.copy()
    env.pop("GITEA_TOKEN", None)
    try:
        command = shlex.split(override) if override else RUNNERS_CMD
        if not command:
            raise ValueError
        result = subprocess.run(
            command,
            env=env, capture_output=True, text=True, timeout=30, check=True,
        )
        return set(result.stdout.splitlines())
    except subprocess.TimeoutExpired:
        raise AuditError("runners unreadable: timeout") from None
    except subprocess.CalledProcessError as error:
        raise AuditError(f"runners unreadable: exit {error.returncode}") from None
    except (OSError, ValueError):
        raise AuditError("runners unreadable") from None


def compare_rules(repo, baseline, live, default_branch=None):
    for name in sorted(baseline.keys() | live.keys()):
        label = f"{repo} {name}"
        if name not in baseline:
            yield f"{label}: rule added"
        elif name not in live:
            yield f"{label}: rule removed"
        else:
            old, new = baseline[name], live[name]
            changed = []
            for key in sorted(old.keys() | new.keys()):
                if key not in old and new[key] in DEFAULT_VALUES:
                    continue
                if key not in old or key not in new:
                    changed.append(key)
                elif key in SET_KEYS:
                    if set_value(key, old[key]) != set_value(key, new[key]):
                        changed.append(key)
                elif old[key] != new[key] or type(old[key]) is not type(new[key]):
                    changed.append(key)
            if changed:
                yield f"{label}: changed keys: {', '.join(changed)}"

    target, main = protected_rule(live, default_branch)
    if main is None:
        looked_for = default_branch or ", ".join(TARGETS)
        yield f"{repo} {target}: missing protection rule (looked for {looked_for})"
        return

    label = f"{repo} {target}"
    required = REQUIRED_PATTERNS | ({"docs/quality-framework/**"} if repo == REFINERY else set())
    missing = required - set_value("protected_file_patterns", main.get("protected_file_patterns"))
    if missing:
        yield f"{label}: protected_file_patterns missing {len(missing)} required entries"
    if main.get("enable_push") and not main.get("enable_push_whitelist"):
        yield f"{label}: unrestricted push (enable_push, enable_push_whitelist)"
    for key in push_whitelist_changes(main):
        yield f"{label}: unsafe push whitelist ({key})"
    if main.get("enable_force_push"):
        yield f"{label}: force push permitted (enable_force_push)"
    if not main.get("block_admin_merge_override"):
        yield f"{label}: admin merge override permitted (block_admin_merge_override)"


def load_baseline(path, parse, section):
    try:
        return parse(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise AuditError("no baseline; run --update-baseline") from None
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        raise AuditError(f"{section} baseline unreadable") from None


def save_baseline(baseline, files, token):
    if any(token in content for content in files.values()):
        raise AuditError("baseline snapshot contains credential data")
    for directory in (baseline, baseline / "protections"):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)

    # Stage every file before publishing any replacements.
    staged = []
    try:
        for path, content in files.items():
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, delete=False,
            ) as output:
                staged.append((Path(output.name), path))
                output.write(content)
        for temporary, path in staged:
            os.replace(temporary, path)
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)


REPOS_FILE = ROOT / "config" / "qf-drift-repos.txt"
MIRRORS_FILE = ROOT / "config" / "qf-drift-mirrors.txt"
VENDORED_FILE = ROOT / "config" / "qf-drift-vendored.txt"
PUBLIC_MIRRORS_FILE = ROOT / "config" / "qf-public-mirrors.txt"
PUBLIC_HOSTS = {"github.com"}
PUBLIC_HEADS_ALLOWED = {"main", "master"}


def vendored_target(value):
    repo, separator, subpath = value.partition("=")
    if "/" not in repo:
        repo = f"{default_owner()}/{repo}"
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise argparse.ArgumentTypeError("expected [OWNER/]REPO[=SUBPATH]")
    parts = PurePosixPath(subpath).parts
    if separator and (not parts or ".." in parts or subpath.startswith("/")):
        raise argparse.ArgumentTypeError("expected a relative gate subpath")
    return repo, "/".join(parts) if separator else ".quality/gates"


def configured_vendored():
    try:
        lines = VENDORED_FILE.read_text(encoding="utf-8").splitlines()
        return dict(vendored_target(entry) for line in lines
                    if (entry := line.split("#", 1)[0].strip()))
    except (OSError, ValueError, argparse.ArgumentTypeError):
        raise AuditError("config/qf-drift-vendored.txt unreadable") from None


def configured_mirrors():
    try:
        lines = MIRRORS_FILE.read_text(encoding="utf-8").splitlines()
        repos = [entry for line in lines if (entry := line.split("#", 1)[0].strip())]
        if not all(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) for repo in repos):
            raise ValueError
        return list(dict.fromkeys(repos))
    except (OSError, ValueError):
        raise AuditError("config/qf-drift-mirrors.txt unreadable") from None


def mirror_address(value):
    address = value.strip()
    url = urlsplit(address if "://" in address else "//" + address)
    path = url.path.rstrip("/").removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9.-]+", url.hostname or "") or not re.fullmatch(
            r"/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", path):
        raise ValueError
    return url.hostname.lower() + path


def compare_mirrors(repos, token):
    for repo in repos:
        section = f"{repo} push mirrors unreadable"
        try:
            mirrors = gitea_json(repo, "push_mirrors", token, section)
            if not isinstance(mirrors, list):
                raise ValueError
            live = {mirror_address(item["remote_address"]) for item in mirrors}
        except GiteaHTTPError as error:
            if error.code in (401, 403):
                raise AuditError(f"token lacks admin read for {repo}") from None
            raise
        except (ValueError, TypeError, AttributeError, KeyError):
            raise AuditError(section) from None

        section = f"{repo} mirrors.txt unreadable"
        try:
            file = gitea_json(repo, "contents/.quality/mirrors.txt?ref=main", token, section)
            content = b64decode("".join(file["content"].split()), validate=True).decode("utf-8")
            listed = {mirror_address(entry) for line in content.splitlines()
                      if (entry := line.split("#", 1)[0].strip())}
        except GiteaHTTPError as error:
            if error.code != 404:
                raise
            listed = set()
        except (ValueError, TypeError, AttributeError, KeyError):
            raise AuditError(section) from None

        if live != listed:
            extra = ", ".join(sorted(live - listed)) or "-"
            missing = ", ".join(sorted(listed - live)) or "-"
            yield f"mirror drift {repo}: live not in mirrors.txt: {extra}; listed but not live: {missing}"


def configured_public_mirrors():
    """Public mirror addresses (host/owner/repo) that must show only main (q87). Listed directly, not read
    from Gitea's push_mirrors: after the cutover there is no Gitea mirror, and GitHub can still hold stray
    heads. Missing file: check nothing."""
    try:
        lines = PUBLIC_MIRRORS_FILE.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    except OSError:
        raise AuditError("config/qf-public-mirrors.txt unreadable") from None
    try:
        addresses = [mirror_address(entry) for line in lines if (entry := line.split("#", 1)[0].strip())]
    except ValueError:
        raise AuditError("config/qf-public-mirrors.txt unreadable") from None
    return list(dict.fromkeys(addresses))


def public_heads(address):
    """Branch names a public mirror shows to anyone. Anonymous: no helper, no prompt. None if unreadable."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false", "SSH_ASKPASS": "/bin/false"}
    env.pop("GITEA_TOKEN", None)
    try:
        result = subprocess.run(
            ["git", "-c", "credential.helper=", "ls-remote", "--heads", f"https://{address}.git"],
            capture_output=True, text=True, timeout=30, env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return [line.split("\t", 1)[1].removeprefix("refs/heads/")
            for line in result.stdout.splitlines() if "\t" in line]


def check_public_heads(addresses, heads=None):
    """Flag any head other than main on a listed public mirror (a Gitea push mirror pushes every branch;
    scripts/public_mirror_push.sh pushes only main and tags). Returns (findings, info); a mirror that
    can't be read (GitHub down) is info, not drift."""
    heads = heads or public_heads
    findings, info = [], []
    for address in addresses:
        if address.split("/", 1)[0] not in PUBLIC_HOSTS:
            info.append(f"public heads not checked for {address}: not a known public host")
            continue
        names = heads(address)
        if names is None:
            info.append(f"public heads unreadable: {address}")
            continue
        stray = sorted(set(names) - PUBLIC_HEADS_ALLOWED)
        if stray:
            shown = ", ".join(stray[:10]) + (f" (+{len(stray) - 10} more)" if len(stray) > 10 else "")
            findings.append(f"public mirror {address} has {len(stray)} non-main head(s): {shown}")
    return findings, info


def configured_repos():
    """QF_DRIFT_REPOS (comma-separated) wins; else config/qf-drift-repos.txt (one per line, # comments);
    else the Refinery and spore. An empty or unreadable file falls back, so the audit never audits nothing."""
    env = os.environ.get("QF_DRIFT_REPOS")
    if env:
        return env.split(",")
    try:
        names = [line.split("#", 1)[0].strip() for line in REPOS_FILE.read_text(encoding="utf-8").splitlines()]
    except OSError:
        names = []
    return [n for n in names if n] or [REFINERY, "spore"]


def state_dir():
    return Path(os.environ.get("QF_DRIFT_STATE") or Path.home() / ".local/state/quality-framework")


def check_approver():
    path = state_dir() / "approver-anchors.log"
    try:
        with path.open("rb") as stream:
            last = deque(stream, maxlen=1)
        if not last:
            return []
        number, head, *tags, _ = last[0].decode("ascii").split()
        if len(tags) > 1 or (tags and not re.fullmatch("[0-9a-f]{12}", tags[0])):
            raise ValueError
        seq = int(number)
        if seq < 0 or not re.fullmatch("[0-9a-f]{12}", head):
            raise ValueError
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return ["approver log mismatch: unreadable anchor"]

    if __name__ != "__main__" or __package__:
        from scripts.qf_approver import client
    else:
        from qf_approver import client
    try:
        reply = client.verify(head, seq)
    except OSError:
        return ["approver unreachable"]
    except (ValueError, RecursionError):
        return ["approver log mismatch: invalid reply"]
    live = reply.get("genesis12")
    if tags and live is not None and tags[0] != live:
        return ["approver chain restarted: anchors are from an older log"]
    if reply.get("ok") is not True:
        return [f"approver log mismatch: {reply.get('error', 'invalid reply')}"]
    return []


SUDO = "/usr/bin/sudo"


def check_sudo_password(run=subprocess.run):
    """q130: once ~/qfx3 apply has run (X3/X5), sudo must ask bill for a password. A sudo upgrade or a new drop-in can
    bring NOPASSWD back; `sudo -n true` then succeeds. Silent before X3 and after an undo (the journal is renamed)."""
    journal = state_dir() / "qfx3" / "journal.json"
    try:
        applied = json.loads(journal.read_text()).get("applied")
    except FileNotFoundError:
        return []
    except (OSError, ValueError, AttributeError):
        return ["sudo check: qfx3 journal unreadable, can't tell whether sudo must ask for a password"]
    if not applied:
        return []
    try:
        out = run([SUDO, "-n", "true"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
                  env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    except FileNotFoundError:
        return [f"sudo check: {SUDO} missing"]
    except (OSError, subprocess.TimeoutExpired):
        return ["sudo check: sudo -n true did not finish"]
    if out.returncode == 0:
        return ["sudo runs without a password again (X3/X5 undone: a NOPASSWD grant came back; "
                "see scripts/qf_x3/README.md, bash ~/qfx3 check)"]
    # Only sudo's own "a password is required" shows the grant is gone; any other refusal proves nothing.
    if "password is required" not in out.stderr.lower():
        return ["sudo check inconclusive: sudo -n true failed without asking for a password: "
                + (out.stderr.strip().splitlines() or ["(no message)"])[0][:120]]
    return []


def handoff_dir():
    return Path(os.environ.get("QF_DRIFT_HANDOFF") or Path.home() / "qf-handoff")


def _real_dirs(parent):
    """(entry, problem) for each child of parent; a child that isn't a plain directory is a problem."""
    for entry in sorted(parent.iterdir()):
        mode = os.lstat(entry).st_mode
        yield entry, None if stat.S_ISDIR(mode) else "not a plain directory"


def _handoff_digest(copy):
    """send.py's item digest of a sealed copy, or a problem string when the seal is broken."""
    lines = []
    for dirpath, dirnames, filenames in os.walk(copy):
        here = Path(dirpath)
        if stat.S_IMODE(os.lstat(here).st_mode) != 0o555:
            return None, "not read-only"
        for name in dirnames + filenames:
            path = here / name
            mode = os.lstat(path).st_mode
            if stat.S_ISDIR(mode):
                continue
            if not stat.S_ISREG(mode):
                return None, "has a link or special file"
            if stat.S_IMODE(mode) != 0o444:
                return None, "not read-only"
            with path.open("rb") as stream:
                lines.append(f"{path.relative_to(copy)}\0{hashlib.file_digest(stream, 'sha256').hexdigest()}\n")
    if not lines:
        return None, "empty"
    return sha256("".join(sorted(lines)).encode()).hexdigest(), None


def check_handoff():
    """Each ~/qf-handoff/<dest>/<figure>/<sha12>/ must be sealed and match an APPROVED send in the log.

    The directory name alone proves nothing: bill owns the copy, so an edit plus a re-digest plus a
    rename gives a self-consistent dir (q78). Only the approval log, held by qf-approver, anchors it.
    Findings name dest and sha12 only, never the figure.
    """
    root = handoff_dir()
    if not root.is_dir():
        return []
    if __name__ != "__main__" or __package__:
        from scripts.qf_approver import client
    else:
        from qf_approver import client
    findings, reachable = [], True
    try:
        for dest, problem in _real_dirs(root):
            if problem:
                findings.append(f"handoff entry {problem}: {dest.name}")
                continue
            for figure, problem in _real_dirs(dest):
                if problem:
                    findings.append(f"handoff entry {problem}: {dest.name}/…")
                    continue
                for copy, problem in _real_dirs(figure):
                    label = f"{dest.name}/…/{copy.name}"
                    if problem or not re.fullmatch("[0-9a-f]{12}", copy.name):
                        findings.append(f"handoff entry {problem or 'unexpected name'}: {label}")
                        continue
                    digest, problem = _handoff_digest(copy)
                    if problem:
                        findings.append(f"handoff copy {problem}: {label}")
                        continue
                    if not reachable:
                        continue
                    try:
                        reply = client.item(copy.name)
                    except OSError:
                        findings.append("approver unreachable")
                        reachable = False
                        continue
                    except (ValueError, RecursionError):
                        findings.append("approver log mismatch: invalid reply")
                        continue
                    if reply.get("ok") is not True:
                        error = reply.get("error", "invalid reply")
                        if error == "invalid request fields":
                            # The installed service rejects the op: it is older than q78.
                            findings.append("approver service predates q78 (no item op); run qfreinstall")
                            reachable = False
                        elif error == "not found":
                            findings.append(f"handoff dir not approved: {label}")
                        else:
                            findings.append(f"approver log mismatch: {error}")
                        continue
                    items = [i for i in reply.get("items", []) if isinstance(i, dict)
                             and i.get("dest") == dest.name and i.get("figure") == figure.name]
                    if not items:
                        findings.append(f"handoff dir not approved: {label}")
                    elif not any(i.get("item_sha256") == digest for i in items):
                        findings.append(f"handoff copy changed: {label}")
    except OSError:
        findings.append("handoff dir unreadable")
    return findings


def risk_register():
    # Private: the rows describe attack surface. review/ is gitignored; docs/ mirrors publicly.
    return Path(os.environ.get("QF_DRIFT_RISK_REGISTER")
                or ROOT / "review/quality-framework/RISK-REGISTER.md")


RISK_COLUMNS = ["ID", "Risk", "Why accepted", "Accepted by", "Accepted", "Review by", "Source"]


def check_risk_register(path=None, today=None):
    """Findings for the private risk register (format: docs/RISK-REGISTER.md): overdue reviews and bad rows.

    Findings name row ids and dates only, never risk text."""
    path = path or risk_register()
    today = today or datetime.now().date()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return ["risk register missing"]
    except (OSError, UnicodeDecodeError):
        return ["risk register unreadable"]

    findings, seen, header = [], set(), False
    for number, line in enumerate(lines, 1):
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells == RISK_COLUMNS:
            header = True
            continue
        if not header or set("".join(cells)) <= set("-: "):
            continue
        rid = cells[0] if re.fullmatch(r"R[0-9]+", cells[0]) else f"line {number}"
        if len(cells) != len(RISK_COLUMNS) or not all(cells):
            findings.append(f"risk register: {rid} needs {len(RISK_COLUMNS)} non-empty fields")
            continue
        if rid.startswith("line ") or rid in seen:
            findings.append(f"risk register: {rid} has a bad or duplicate id")
            continue
        seen.add(rid)
        try:
            if not all(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", cells[i]) for i in (4, 5)):
                raise ValueError
            accepted, review = (datetime.strptime(cells[i], "%Y-%m-%d").date() for i in (4, 5))
        except ValueError:
            findings.append(f"risk register: {rid} has a date that isn't YYYY-MM-DD")
            continue
        if review <= accepted:
            findings.append(f"risk register: {rid} review date is not after its accepted date")
        elif review < today:
            findings.append(f"risk register: {rid} review overdue since {review}")
    if not header:
        return ["risk register has no table with the expected columns"]
    if not seen and not findings:
        return ["risk register is empty"]
    return findings


def mark_new(report, count, token):
    """Prefix findings not reported on the previous nightly run with "NEW: " and remember this run's set.

    Persistent drift with nothing new gets one "DRIFT persists" line first, so it still alerts every night.
    If the state can't be read or written, every finding counts as new (alert all rather than none).
    """
    findings = [" ".join(line.splitlines()) for line in report[:count]]
    path = state_dir() / "alerted-findings.txt"
    notes = []
    try:
        prior = set(path.read_text(encoding="utf-8").splitlines())
    except FileNotFoundError:
        prior = set()
    except (OSError, UnicodeError):
        prior, notes = set(), ["alerted-findings state unreadable; every finding counts as new"]
    content = "".join(line + "\n" for line in findings)
    staged = None
    try:
        if token and token in content:
            raise OSError("credential data")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
            staged = Path(output.name)
            output.write(content)
        os.replace(staged, path)
    except OSError:
        if staged:
            staged.unlink(missing_ok=True)
        prior, notes = set(), ["alerted-findings state could not be written; every finding counts as new"]
    lines = [f"NEW: {line}" if line not in prior else line for line in findings]
    if not any(line.startswith("NEW: ") for line in lines):
        lines.insert(0, f"DRIFT persists: {count} finding(s), none new since the last run; "
                        "tie each to its PR or decision, then fix it or run --update-baseline")
    return lines + report[count:] + notes


WORKFLOW_DIRS = (".gitea/workflows/", ".github/workflows/")
TOOLCACHE = b"act-toolcache"


TEST_TOOLS = {"pytest", "py.test", "unittest", "tox", "nox", "ctest", "shellcheck", "nextest"}
TASK_RUNNERS = {"just", "make", "npm", "pnpm", "yarn", "cargo", "go"}
WRAPPERS = {"uv", "poetry", "pdm", "hatch", "pipenv", "env", "timeout", "time", "nice", "sudo", "npx", "xvfb-run", "coverage"}
TEST_TARGET = re.compile(r"(?:tests?|ci|check|lint|nextest)(?:[-_:][\w:-]+)?")
# BaseLoader keeps every value a string. The memory limit stops a small file whose aliases expand to gigabytes.
YAML_TO_JSON = ("import json, resource, sys, yaml; resource.setrlimit(resource.RLIMIT_AS, (2**29, 2**29)); "
                "print(json.dumps(yaml.load(sys.stdin.buffer.read(), Loader=yaml.BaseLoader)))")


class NoYaml(Exception):
    """No Python here can read YAML."""


def read_yaml(content):
    """YAML as JSON types, through the Refinery's own venv: cron's /usr/bin/python3 -E -s has no PyYAML on dma64.
    The child gets an empty environment, so the audit's token doesn't reach it."""
    for python in (str(ROOT / ".venv/bin/python"), sys.executable):
        try:
            if subprocess.run([python, "-I", "-c", "import yaml"], env={}, capture_output=True, timeout=30).returncode:
                continue
        except (OSError, subprocess.TimeoutExpired):
            continue
        done = subprocess.run([python, "-I", "-c", YAML_TO_JSON], input=content, env={}, capture_output=True,
                              timeout=30, check=True)
        return json.loads(done.stdout)
    raise NoYaml


def tested_by(stage):
    """The test command this pipe stage runs, or None. Only the command counts: `grep pytest x` runs grep."""
    words = [word.strip("(){}!") for word in stage.split()]
    words = [word for word in words if word]
    while words and (re.fullmatch(r"\w+=.*", words[0]) or words[0] in {"if", "then", "else", "do", "while"}):
        words.pop(0)
    if not words:
        return None
    first, rest = words[0].rsplit("/", 1)[-1], words[1:]
    if first in TEST_TOOLS:
        return first
    if first.startswith("python") and "-m" in rest[:-1]:
        module = rest[rest.index("-m") + 1]
        return module if module in TEST_TOOLS else None
    if first in WRAPPERS:
        # The wrapped command starts at one of the next words; options and their values come before it.
        return next((hit for n in range(len(rest)) if (hit := tested_by(" ".join(rest[n:])))), None)
    if first in TASK_RUNNERS:
        for word in rest:
            if word in {"install", "add", "i"}:
                return None
            if TEST_TARGET.fullmatch(word):
                return f"{first} {word}"
    return None


def piped_tests(run):
    """Test commands in a step's script whose exit code a pipe hides. A `bash -c "..."` string isn't read."""
    run = re.sub(r"\\\n", " ", run)
    run = re.sub(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n(?:.*?\n)??\s*\2(?=\n|$)", "", run, flags=re.S)
    run = re.sub(r"(?m)(^|\s)#.*$", "", run)
    if re.search(r"\bset\s+-[^\n;&|]*\bpipefail\b|\bPIPESTATUS\b", run):
        return []
    run = re.sub(r"'[^'\n]*'|\"[^\"\n]*\"", "''", run)                          # a | inside quotes is no pipe
    run = re.sub(r"(?m)^\s*\(?[\w*.?-]+(?:\s*\|\s*[\w*.?-]+)*\)", "", run)     # nor is one in a case label
    parts = re.split(r"\n|&&|\|\||;|\$\(|`", run)
    # The last stage's exit code is the one that counts.
    return [hit for part in parts for stage in part.split("|")[:-1] if (hit := tested_by(stage))]


def check_piped_tests(where, content):
    """gitea/runner 6.2.1 runs a step without `shell:` as `bash -e`, so `pytest | tee log` passes when pytest fails.
    2.2.0 added pipefail. `shell: bash` still adds it (both tried on 6.2.1, 2026-12-29)."""
    def shell(node):
        return ((node.get("defaults") or {}).get("run") or {}).get("shell")

    odd, findings = f"piped-test: {where} can't be read as a workflow", []
    try:
        workflow = read_yaml(content) or {}
        default, jobs = shell(workflow), (workflow.get("jobs") or {}).items()
    except NoYaml:
        return ["piped-test: workflows not checked, no Python here has PyYAML (run `uv sync --inexact`)"]
    except Exception:   # broken YAML or an odd shape, such as a list for a map: say so, never pass it silently
        return [odd]
    for name, job in jobs:
        try:
            for step in (job or {}).get("steps") or []:
                used = step.get("shell") or shell(job) or default or ""
                if used == "bash" or "pipefail" in used:
                    continue
                findings.extend(f"piped-test: {where} job {name} pipes `{command}`, so its failure doesn't fail the "
                                "step; add `set -o pipefail` or `shell: bash`"
                                for command in piped_tests(step.get("run") or ""))
        except Exception:   # one odd job doesn't hide the others
            findings.append(odd)
    return findings


def check_toolcache(repos, token):
    """QF f11b: a workflow on a repo's default branch that names `act-toolcache` can mount the runner's shared job
    cache itself (job-level container volumes are always allowed for it, act_runner v2.2.0 run_context.go:228-238),
    bypassing the per-job tmpfs. One finding per file; an unreadable repo is one finding, never a silent pass."""
    findings = []
    for repo in repos:
        full = f"{default_owner()}/{repo}"
        section = f"toolcache: {repo} workflows unreadable"
        try:
            branch = gitea_json(full, "", token, section)["default_branch"]
            entries, page = [], 1
            while True:   # Gitea pages a large recursive tree; `truncated` means another page follows
                path = f"git/trees/{quote(branch, safe='')}?recursive=1&per_page=10000"
                tree = gitea_json(full, path if page == 1 else f"{path}&page={page}", token, section)
                entries.extend(tree["tree"])
                if not tree.get("truncated"):
                    break
                if page >= 50 or not tree["tree"]:
                    findings.append(f"toolcache: {repo} tree truncated; workflows not fully checked")
                    break
                page += 1
            for entry in entries:
                path = entry["path"]
                if entry["type"] != "blob" or not path.startswith(WORKFLOW_DIRS):
                    continue
                blob = gitea_json(full, f"git/blobs/{quote(entry['sha'], safe='')}", token, section)
                content = b64decode("".join(blob["content"].split()), validate=True)
                if TOOLCACHE in content:
                    findings.append(f"toolcache: {repo}:{path} names act-toolcache (shared job cache; QF f11)")
                if path.endswith((".yml", ".yaml")):
                    findings.extend(line for line in check_piped_tests(f"{repo}:{path}", content)
                                    if line not in findings)
        except AuditError as error:
            findings.append(str(error))
        except (TypeError, ValueError, KeyError, AttributeError):
            findings.append(section)
    return findings


def audit(update, token, vendored=()):
    if not token:
        raise AuditError("GITEA_TOKEN is required")
    governed = configured_vendored()
    repos = list(dict.fromkeys(name.strip() for name in configured_repos() if name.strip()))
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", repo) for repo in repos):
        raise AuditError("invalid QF_DRIFT_REPOS")
    state = state_dir()
    baseline = state / "drift-baseline"
    paths = {repo: baseline / "protections" / f"{repo}.json" for repo in repos}
    runners_path = baseline / "runners.txt"

    if not update:
        prior = {
            repo: load_baseline(path, lambda content: parse_rules(json.loads(content)),
                                f"{repo} protections")
            for repo, path in paths.items()
        }
        prior_runners = load_baseline(runners_path, lambda content: set(content.splitlines()), "runners")

    live = {repo: live_rules(repo, token) for repo in repos}
    runners = live_runners()
    if update:
        files = {
            paths[repo]: json.dumps(list(rules.values()), indent=2, sort_keys=True,
                                    ensure_ascii=False) + "\n"
            for repo, rules in live.items()
        }
        files[runners_path] = "".join(line + "\n" for line in sorted(runners))
        try:
            save_baseline(baseline, files, token)
        except OSError:
            raise AuditError("baseline could not be saved") from None
        return [f"saved {path.relative_to(baseline)}" for path in files], 0, 0, 0

    discovery_info, defaults = [], {}
    discovered = list(discovery(live, token, discovery_info, defaults))
    findings = [line for repo in repos for line in compare_rules(
        repo, prior[repo], live[repo], defaults.get(repo.casefold()))]
    findings.extend(discovered)
    added, removed = runners - prior_runners, prior_runners - runners
    if added or removed:
        names = sorted({line.split("|", 2)[1].strip() for line in added | removed
                        if line.count("|") >= 2})
        findings.append(f"runners: +{len(added)} -{len(removed)} (names: {', '.join(names)})")
    gate_findings, info = compare_vendored(governed, vendored, token)
    findings.extend(check_approver())
    findings.extend(f for f in check_handoff() if f not in findings)
    findings.extend(check_risk_register())
    findings.extend(check_sudo_password())
    findings.extend(check_toolcache(repos, token))
    findings.extend(gate_findings)
    findings.extend(compare_mirrors(configured_mirrors(), token))
    public_findings, public_info = check_public_heads(configured_public_mirrors())
    findings.extend(public_findings)
    info = list(info) + public_info + discovery_info
    return findings + info, len(findings), len(added), len(removed)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update-baseline", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--vendored", action="append", type=vendored_target, default=[],
                        metavar="[OWNER/]REPO[=SUBPATH]", help="Check an additional gate copy (missing is informational unless governed)")
    args = parser.parse_args()

    token = os.environ.get("GITEA_TOKEN", "")
    findings = added = removed = errors = 0
    try:
        report, findings, added, removed = audit(args.update_baseline, token, args.vendored)
        result = "DRIFT" if findings else "OK"
    except AuditError as error:
        report = [str(error)]
        result = "FAIL"
        errors = 1

    # Only the nightly run (no mode flag) tracks what it has alerted; --check and --update-baseline leave it alone.
    if not (args.check or args.update_baseline):
        if result == "DRIFT":
            report = mark_new(report, findings, token)
        elif result == "OK":
            try:
                (state_dir() / "alerted-findings.txt").unlink(missing_ok=True)
            except OSError:
                report.append("alerted-findings state could not be cleared")
                result = "FAIL"
                errors = 1

    try:
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a", encoding="utf-8") as log:
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            log.write(f"{now} {result} findings={findings} runners_added={added} "
                      f"runners_removed={removed} errors={errors}\n")
    except OSError:
        report.append("audit log could not be written")
        result = "FAIL"
    for line in report or ["no drift"]:
        line = " ".join(line.splitlines())
        print(line.replace(token, "[redacted]") if token else line)
    if result == "FAIL" and os.environ.get("QF_DRIFT_WRAPPER") == "1":
        return 3  # Distinguish errors from findings without parsing user-controlled text.
    return int(result != "OK")


if __name__ == "__main__":
    raise SystemExit(main())
