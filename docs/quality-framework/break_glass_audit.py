"""Report merged PRs with break-glass evidence or unmet branch protections."""

import argparse
from datetime import date, datetime, time, timezone
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
from urllib.parse import quote

if __package__:
    from .gates.common import gitea_get, get_list, paginated, repo_endpoint
else:
    from gates.common import gitea_get, get_list, paginated, repo_endpoint


BOOTSTRAP_MARKER = "Merged-by: gate_bootstrap.py"
MERGE_MARKERS = {"Merged-by: gitea_pr.py", "Merged-by: break_glass.py"}
DEFAULT_GATE_CONTEXT = "QF gate B / *"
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


def flags_for(get, endpoint, pr, rule, merged_at, records, scoped_required=(), gate_contexts=()):
    flags = []
    number = pr["number"]
    patterns = (rule.get("protected_file_patterns") or "").split(";")
    patterns = [pattern.strip() for pattern in patterns if pattern.strip()]
    changed_gate = False
    if patterns or gate_contexts:
        paths = {file["filename"] for file in paginated(
            get, f"{endpoint}/pulls/{number}/files", until_empty=bool(gate_contexts),
        )}
        if any(fnmatchcase(path, pattern) for path in paths for pattern in patterns):
            flags.append("protected_file")
        changed_gate = bool(gate_contexts) and any(
            path.startswith((".gitea/", ".quality/gates/")) for path in paths
        )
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
        if changed_gate and any(states == {"success"} and fnmatchcase(context, pattern)
                                for context, (_, states) in latest.items()
                                for pattern in gate_contexts):
            flags.append(GREEN_CHANGED_GATE)
    if number in records:
        flags.append("break_glass_record")
    message = ""
    if merge_sha := pr.get("merge_commit_sha"):
        commit = get(f"{endpoint}/git/commits/{quote(merge_sha, safe='')}") or {}
        message = (commit.get("commit") or {}).get("message") or commit.get("message") or ""
    if BOOTSTRAP_MARKER in message:
        flags.append("gate_bootstrap")
    elif (pr.get("base") or {}).get("ref") == "main" and merged_at >= RAW_MERGE_CUTOFF:
        if MERGE_MARKERS.isdisjoint(line.strip() for line in message.splitlines()):
            flags.append("raw_merge")
    return flags


def bootstrap_records(path, owner):
    try:
        log = path.open(encoding="utf-8")
    except FileNotFoundError:
        return {}
    with log:
        records = {}
        for line in log:
            entry = json.loads(line)
            if entry.get("kind") == "gate-bootstrap" and entry.get("owner") == owner:
                key = (entry["repo"], entry["pr"], entry["head"])
                if entry.get("merged") or not records.get(key, {}).get("merged"):
                    records[key] = entry
        return records


def audit(args, get):
    since = datetime.combine(args.since, time.min, tzinfo=timezone.utc)
    scoped_required = [pattern for owner, pattern in args.scoped_required if owner == args.owner]
    gate_contexts = args.gate_context or [DEFAULT_GATE_CONTEXT]
    bootstrap_log = bootstrap_records(args.records.parent / "break-glass.log", args.owner)
    flagged = []
    for repo in args.repos.split(","):
        repo = repo.strip()
        endpoint = repo_endpoint(args.owner, repo)
        records = record_numbers(args.records, args.owner, repo)
        rules = get_list(get, f"{endpoint}/branch_protections")
        for pr in paginated(get, f"{endpoint}/pulls?state=closed"):
            if pr["merged"] is not True:
                continue
            merged_at = timestamp(pr["merged_at"])
            if merged_at < since:
                continue
            branch = pr["base"]["ref"]
            rule = next((rule for rule in rules
                         if branch in (rule.get("rule_name"), rule.get("branch_name"))), {})
            flags = flags_for(get, endpoint, pr, rule, merged_at, records, scoped_required, gate_contexts)
            if flags:
                # The PR list leaves merged_by empty on Gitea 1.27; the single-PR GET fills it (checked on #486).
                merged_by = (pr.get("merged_by") or {}).get("login")
                if not merged_by:
                    single = get(f"{endpoint}/pulls/{pr['number']}")
                    merged_by = ((single or {}).get("merged_by") or {}).get("login")
                entry = {
                    "repo": f"{args.owner}/{repo}",
                    "pr": pr["number"],
                    "merged_at": pr["merged_at"],
                    "merged_by": merged_by or "unknown",
                    "flags": flags,
                }
                if "gate_bootstrap" in flags:
                    record = bootstrap_log.get((repo, pr["number"], pr["head"]["sha"]))
                    if record is not None:
                        if "break_glass_record" not in flags:
                            flags.append("break_glass_record")
                        entry["break_glass_record"] = record
                flagged.append(entry)
    return flagged


def scoped_requirement(value):
    owner, separator, pattern = value.partition("=")
    if not separator or not owner.strip() or not pattern.strip():
        raise argparse.ArgumentTypeError("expected <owner>=<glob>")
    return owner, pattern


def main(argv=None, *, api=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--repos", required=True)
    parser.add_argument("--since", type=date.fromisoformat, required=True)
    parser.add_argument("--records", type=Path,
                        default=Path.home() / ".local/state/quality-framework/break-glass")
    parser.add_argument("--scoped-required", action="append", type=scoped_requirement, default=[],
                        metavar="<owner>=<glob>", help="Required scoped status glob (repeatable)")
    parser.add_argument("--gate-context", action="append", metavar="GLOB",
                        help=f"Gate status glob (repeatable, default: {DEFAULT_GATE_CONTEXT})")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    try:
        flagged = audit(args, api if api is not None else gitea_get)
        if args.json is not None:
            args.json.write_text(json.dumps(flagged, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        print(f"Audit failed: {type(exc).__name__}")
        return 2
    for entry in flagged:
        print(f"{entry['repo']}#{entry['pr']} merged {entry['merged_at']} by "
              f"{entry['merged_by']}: {', '.join(entry['flags'])}")
    print(f"{len(flagged)} flagged PR(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
