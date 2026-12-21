"""Report merged PRs with break-glass evidence or unmet branch protections."""

import argparse
from datetime import date, datetime, time, timezone
from fnmatch import fnmatchcase
from functools import partial
import json
from pathlib import Path
import re
from urllib.parse import quote

if __package__:
    from .gates.common import gitea_get, get_list, paginated, repo_endpoint
else:
    from gates.common import gitea_get, get_list, paginated, repo_endpoint


BOOTSTRAP_MARKER = "Merged-by: gate_bootstrap.py"
MERGE_BOTS = {"qf-merger"}
MERGE_MARKERS = {"Merged-by: gitea_pr.py", "Merged-by: break_glass.py"}
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GATE_CONTEXTS = ROOT / "config/qf-gate-contexts.txt"
DEFAULT_ACKS = ROOT / "state/qf-audit-acks.jsonl"
GATE_PATHS = {
    ".gitea/workflows/": "workflow changed",
    ".quality/gates/": "judge bundle changed",
    ".gitea/": "other .gitea path",
}
APPROVED_GATE_CHANGE = "approved-gate-change"
GREEN_CHANGED_GATE = ("green gate on a PR that changed the gate "
                      "(route B: the PR's own workflow judged it)")
RAW_MERGE_CUTOFF = datetime(2026, 12, 7, tzinfo=timezone.utc)


def record_numbers(directory, owner, repo):
    qualified = f"{owner}/{repo}"
    # Saved rule snapshots contain only the rule. The filename identifies the PR.
    snapshot = re.compile(
        rf"\d{{8}}T\d{{6}}(?:\.\d{{6}})?Z-{re.escape(owner)}-{re.escape(repo)}-(\d+)\.json"
    )
    numbers = set()
    for path in directory.glob("*.json"):
        record = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise ValueError("Expected a break-glass record object")
        if record.get("repo") in (qualified, repo) and record.get("owner", owner) == owner:
            if type(record.get("pr")) is int:
                numbers.add(record["pr"])
        elif match := snapshot.fullmatch(path.name):
            numbers.add(int(match[1]))
    return numbers


def timestamp(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Expected a timestamp with a UTC offset")
    return result


def flags_for(get, endpoint, pr, rule, merged_at, records, scoped_required=(),
              gate_contexts=(), *, files=None, approved=False):
    flags = []
    number = pr["number"]
    patterns = (rule.get("protected_file_patterns") or "").split(";")
    patterns = [pattern.strip() for pattern in patterns if pattern.strip()]
    if files is None and (patterns or gate_contexts):
        files = list(paginated(get, f"{endpoint}/pulls/{number}/files", until_empty=True))
    paths = {file["filename"] for file in files or ()}
    paths.update(file["previous_filename"] for file in files or () if file.get("previous_filename"))
    if any(fnmatchcase(path, pattern) for path in paths for pattern in patterns):
        flags.append("protected_file")
    evidence = {}
    for path in sorted(paths):
        for prefix, label in GATE_PATHS.items():
            if path.startswith(prefix):
                evidence.setdefault(label, []).append(path)
                break
    gate_details = "; ".join(f"{label}: {', '.join(paths)}" for label, paths in evidence.items())
    changed_gate = evidence and gate_contexts
    required = rule.get("status_check_contexts") if rule.get("enable_status_check") else ()
    if required or scoped_required or changed_gate:
        sha = quote(pr["head"]["sha"], safe="")
        successful = set()
        latest = {}
        for status in paginated(get, f"{endpoint}/commits/{sha}/statuses", until_empty=True):
            created = timestamp(status["created_at"])
            if created > merged_at:
                continue
            context = status["context"]
            state = status.get("state", status.get("status"))
            if state == "success":
                successful.add(context)
            if context not in latest or created > latest[context][0]:
                latest[context] = (created, {state})
            elif created == latest[context][0]:
                latest[context][1].add(state)

        if set(required or ()) - successful:
            flags.append("missing_status")
        for pattern in scoped_required:
            matching = {context: states for context, (_, states) in latest.items()
                        if fnmatchcase(context, pattern)}
            if not matching or any(len(states) == 1 and states != {"success"}
                                   for states in matching.values()):
                flags.append(f"missing_status: {pattern}")
            for context, states in sorted(matching.items()):
                if len(states) > 1:
                    flag = f"ambiguous_status: {context}"
                    if flag not in flags:
                        flags.append(flag)
        if changed_gate:
            matching = {context: states for context, (_, states) in latest.items()
                        if any(fnmatchcase(context, pattern) for pattern in gate_contexts)}
            for context, states in sorted(matching.items()):
                flag = f"ambiguous_status: {context}"
                if len(states) > 1 and flag not in flags:
                    flags.append(flag)
            if not approved and any(states == {"success"} for states in matching.values()):
                flags.append(f"{GREEN_CHANGED_GATE}: {gate_details}")
    if approved and evidence:
        flags.append(f"{APPROVED_GATE_CHANGE}: {gate_details}")
    if number in records:
        flags.append("break_glass_record")
    message = ""
    if merge_sha := pr.get("merge_commit_sha"):
        commit = get(f"{endpoint}/git/commits/{quote(merge_sha, safe='')}") or {}
        message = (commit.get("commit") or {}).get("message") or commit.get("message") or ""
    if BOOTSTRAP_MARKER in message:
        flags.append("gate_bootstrap")
    elif (pr.get("base") or {}).get("ref") == "main" and merged_at >= RAW_MERGE_CUTOFF:
        if ((pr.get("merged_by") or {}).get("login") not in MERGE_BOTS
                and MERGE_MARKERS.isdisjoint(line.strip() for line in message.splitlines())):
            flags.append("raw_merge")
    return flags


def merge_records(path, owner):
    try:
        log = path.open(encoding="utf-8")
    except FileNotFoundError:
        return {}, set()
    with log:
        records, approved = {}, set()
        for line in log:
            entry = json.loads(line)
            if entry.get("kind") == "gate-bootstrap" and entry.get("owner") == owner:
                key = (entry["repo"], entry["pr"], entry["head"])
                if entry.get("merged") or not records.get(key, {}).get("merged"):
                    records[key] = entry
            if (entry.get("merge_result") or {}).get("merged") is True:
                approved.add((entry["repo"], entry["pr"]))
        return records, approved


def gate_context_config(path):
    contexts = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        repo, separator, pattern = line.partition("\t")
        if not separator or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not pattern.strip():
            raise ValueError("Expected OWNER/REPO followed by a tab and a gate status glob")
        contexts.setdefault(repo, []).append(pattern.strip())
    return contexts


def load_acks(path):
    try:
        source = path.open(encoding="utf-8")
    except FileNotFoundError:
        return set()
    acks = set()
    with source:
        for line in source:
            if not line.strip():
                continue
            entry = json.loads(line)
            repo, pr, head, kind = (entry[key] for key in ("repo", "pr", "head_sha", "kind"))
            if type(pr) is not int or not all(isinstance(value, str) and value
                                             for value in (repo, head, kind)):
                raise ValueError("Expected a repo, PR number, head SHA, and finding kind")
            acks.add((repo, pr, head, kind))
    return acks


def add_findings(entry, flags, acks):
    findings, acknowledged = [], []
    for message in flags:
        kind = ("green-gate-change" if message.startswith(GREEN_CHANGED_GATE)
                else message.partition(":")[0])
        finding = {"kind": kind, "message": message}
        key = (entry["repo"], entry["pr"], entry["head_sha"], kind)
        if kind == APPROVED_GATE_CHANGE or key in acks:
            acknowledged.append(finding)
        else:
            findings.append(finding)
    return {**entry, "flags": [finding["message"] for finding in findings],
            "findings": findings, "acknowledged": acknowledged}


def list_with_total(get, path, headers):
    total = None

    def get_page(page):
        nonlocal total
        result = get(page)
        if total is None and headers.get("x-total-count") is not None:
            total = int(headers["x-total-count"])
        return result

    items = list(paginated(get_page, path, until_empty=True))
    return items, total


def coverage_message(listing, actual, expected):
    return f"incomplete coverage: {listing} returned {actual} of {expected}"


def audit(args, get, headers):
    since = datetime.combine(args.since, time.min, tzinfo=timezone.utc)
    scoped_required = [pattern for owner, pattern in args.scoped_required if owner == args.owner]
    contexts = {} if args.gate_context else gate_context_config(args.gate_contexts_file)
    acks = load_acks(args.acks)
    bootstrap_log, approved = merge_records(args.records.parent / "break-glass.log", args.owner)
    flagged = []
    for repo in args.repos.split(","):
        repo = repo.strip()
        qualified = f"{args.owner}/{repo}"
        endpoint = repo_endpoint(args.owner, repo)
        gate_contexts = args.gate_context or contexts.get(qualified, ())
        records = record_numbers(args.records, args.owner, repo)
        rules = get_list(get, f"{endpoint}/branch_protections")
        pulls, total = list_with_total(get, f"{endpoint}/pulls?state=closed", headers)
        if total is not None and len(pulls) != total:
            flagged.append(add_findings(
                {"repo": qualified, "pr": None, "head_sha": None},
                [coverage_message("closed PR listing", len(pulls), total)], acks,
            ))
        for pr in pulls:
            if pr["merged"] is not True:
                continue
            merged_at = timestamp(pr["merged_at"])
            if merged_at < since:
                continue
            number, head = pr["number"], pr["head"]["sha"]
            branch = pr["base"]["ref"]
            rule = next((rule for rule in rules
                         if branch in (rule.get("rule_name"), rule.get("branch_name"))), {})
            files, file_total = list_with_total(get, f"{endpoint}/pulls/{number}/files", headers)
            # The PR list can leave merged_by empty, while the single-PR GET fills it.
            merged_by = (pr.get("merged_by") or {}).get("login")
            count = pr.get("changed_files")
            if count is None or not merged_by:
                single = get(f"{endpoint}/pulls/{number}") or {}
                if count is None:
                    count = single.get("changed_files")
                if not merged_by:
                    pr = {**pr, "merged_by": single.get("merged_by")}
                    merged_by = (pr.get("merged_by") or {}).get("login")
            flags = flags_for(get, endpoint, pr, rule, merged_at, records, scoped_required,
                              gate_contexts, files=files, approved=(qualified, number) in approved)
            if count is None:
                count = file_total
            if count is not None and len(files) != count:
                flags.append(coverage_message("changed-file listing", len(files), count))
            if flags:
                entry = {
                    "repo": qualified,
                    "pr": number,
                    "head_sha": head,
                    "merged_at": pr["merged_at"],
                    "merged_by": merged_by or "unknown",
                }
                if "gate_bootstrap" in flags:
                    record = bootstrap_log.get((repo, number, head))
                    if record is not None:
                        if "break_glass_record" not in flags:
                            flags.append("break_glass_record")
                        entry["break_glass_record"] = record
                flagged.append(add_findings(entry, flags, acks))
    return flagged


def scoped_requirement(value):
    owner, separator, pattern = value.partition("=")
    if not separator or not owner.strip() or not pattern.strip():
        raise argparse.ArgumentTypeError("expected <owner>=<glob>")
    return owner, pattern


def main(argv=None, *, api=None, response_headers=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--repos", required=True)
    parser.add_argument("--since", type=date.fromisoformat, required=True)
    parser.add_argument("--records", type=Path,
                        default=Path.home() / ".local/state/quality-framework/break-glass")
    parser.add_argument("--scoped-required", action="append", type=scoped_requirement, default=[],
                        metavar="<owner>=<glob>", help="Required scoped status glob (repeatable)")
    parser.add_argument("--gate-context", action="append", metavar="GLOB",
                        help="Override configured gate status globs (repeatable)")
    parser.add_argument("--gate-contexts-file", type=Path, default=DEFAULT_GATE_CONTEXTS,
                        help="Tab-separated repository and gate status glob")
    parser.add_argument("--acks", type=Path, default=DEFAULT_ACKS,
                        help="JSONL acknowledgment file keyed by repo, pr, head_sha and kind")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    try:
        headers = {} if response_headers is None else response_headers
        get = api if api is not None else partial(gitea_get, response_headers=headers)
        flagged = audit(args, get, headers)
        if args.json is not None:
            args.json.write_text(json.dumps(flagged, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        print(f"Audit failed: {type(exc).__name__}")
        return 2
    for entry in flagged:
        label = entry["repo"]
        if entry["pr"] is not None:
            label += f"#{entry['pr']} merged {entry['merged_at']} by {entry['merged_by']}"
        if entry["flags"]:
            print(f"{label}: {', '.join(entry['flags'])}")
        for finding in entry["acknowledged"]:
            print(f"{label}: acknowledged {finding['message']}")
    print(f"{sum(entry['pr'] is not None and bool(entry['flags']) for entry in flagged)} flagged PR(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
