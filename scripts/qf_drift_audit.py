"""Audit Gitea branch protections and runner inventory against an approved baseline."""

import argparse
from datetime import datetime
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "state/qf-drift-audit.log"
REFINERY = "Uncle-J-s-Refinery"
REQUIRED_PATTERNS = {".gitea/workflows/**", ".github/workflows/**", ".quality/**"}
TARGETS = ("main", "master", "trunk")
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


def live_rules(repo, token):
    base = (os.environ.get("QF_DRIFT_GITEA") or "http://10.0.0.100:3000").rstrip("/")
    owner = quote(os.environ.get("QF_DRIFT_OWNER") or "bill", safe="")
    endpoint = f"{base}/api/v1/repos/{owner}/{quote(repo, safe='')}/branch_protections"
    section = f"{repo} protections unreadable"
    try:
        req = Request(endpoint, headers={"Authorization": f"token {token}"}, method="GET")
        with build_opener(NoRedirect()).open(req, timeout=20) as response:
            return parse_rules(json.load(response))
    except HTTPError as error:
        error.close()
        raise AuditError(f"{section}: HTTP {error.code}") from None
    except (OSError, HTTPException, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        raise AuditError(section) from None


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


def compare_rules(repo, baseline, live):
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

    # The protected trunk: main, else master, else trunk (the same order as qf-drop/council/forge-locks.sh,
    # which names each rule after its branch). Matched by rule name, then by branch name.
    target, main = None, None
    for name in TARGETS:
        main = live.get(name) or next(
            (rule for rule in live.values() if rule.get("branch_name") == name), None)
        if main is not None:
            target = name
            break
    if main is None:
        yield f"{repo} main: missing protection rule (looked for {', '.join(TARGETS)})"
        return

    label = f"{repo} {target}"
    required = REQUIRED_PATTERNS | ({"docs/quality-framework/**"} if repo == REFINERY else set())
    missing = required - set_value("protected_file_patterns", main.get("protected_file_patterns"))
    if missing:
        yield f"{label}: protected_file_patterns missing {len(missing)} required entries"
    if main.get("enable_push") and not main.get("enable_push_whitelist"):
        yield f"{label}: unrestricted push (enable_push, enable_push_whitelist)"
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


def audit(update, token):
    if not token:
        raise AuditError("GITEA_TOKEN is required")
    repos = list(dict.fromkeys(name.strip() for name in configured_repos() if name.strip()))
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", repo) for repo in repos):
        raise AuditError("invalid QF_DRIFT_REPOS")
    state = Path(os.environ.get("QF_DRIFT_STATE") or Path.home() / ".local/state/quality-framework")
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

    findings = [line for repo in repos for line in compare_rules(repo, prior[repo], live[repo])]
    added, removed = runners - prior_runners, prior_runners - runners
    if added or removed:
        names = sorted({line.split("|", 2)[1].strip() for line in added | removed
                        if line.count("|") >= 2})
        findings.append(f"runners: +{len(added)} -{len(removed)} (names: {', '.join(names)})")
    return findings, len(findings), len(added), len(removed)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update-baseline", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()

    token = os.environ.get("GITEA_TOKEN", "")
    findings = added = removed = errors = 0
    try:
        report, findings, added, removed = audit(args.update_baseline, token)
        result = "DRIFT" if findings else "OK"
    except AuditError as error:
        report = [str(error)]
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
    return int(result != "OK")


if __name__ == "__main__":
    raise SystemExit(main())
