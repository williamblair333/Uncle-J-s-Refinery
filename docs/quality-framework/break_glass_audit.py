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


MERGE_MARKERS = {"Merged-by: gitea_pr.py", "Merged-by: break_glass.py"}
RAW_MERGE_CUTOFF = datetime(2026, 12, 7, tzinfo=timezone.utc)


def record_numbers(directory, owner, repo):
    qualified = f"{owner}/{repo}"
    # Saved rule snapshots contain only the rule. The filename identifies the PR.
    snapshot = re.compile(rf"\d{{8}}T\d{{6}}Z-{re.escape(owner)}-{re.escape(repo)}-(\d+)\.json")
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


def flags_for(get, endpoint, pr, rule, merged_at, records):
    flags = []
    number = pr["number"]
    patterns = (rule.get("protected_file_patterns") or "").split(";")
    patterns = [pattern.strip() for pattern in patterns if pattern.strip()]
    if patterns:
        files = paginated(get, f"{endpoint}/pulls/{number}/files")
        if any(fnmatchcase(file["filename"], pattern) for file in files for pattern in patterns):
            flags.append("protected_file")
    required = rule.get("status_check_contexts") if rule.get("enable_status_check") else ()
    if required:
        sha = quote(pr["head"]["sha"], safe="")
        statuses = paginated(get, f"{endpoint}/commits/{sha}/statuses")
        successful = {
            status["context"] for status in statuses
            if status.get("state", status.get("status")) == "success"
            and timestamp(status["created_at"]) <= merged_at
        }
        if set(required) - successful:
            flags.append("missing_status")
    if number in records:
        flags.append("break_glass_record")
    if (pr.get("base") or {}).get("ref") == "main" and merged_at >= RAW_MERGE_CUTOFF:
        merge_sha = pr.get("merge_commit_sha")
        if not merge_sha:
            flags.append("raw_merge")
        else:
            commit = get(f"{endpoint}/git/commits/{quote(merge_sha, safe='')}") or {}
            message = (commit.get("commit") or {}).get("message") or commit.get("message") or ""
            if MERGE_MARKERS.isdisjoint(line.strip() for line in message.splitlines()):
                flags.append("raw_merge")
    return flags


def audit(args, get):
    since = datetime.combine(args.since, time.min, tzinfo=timezone.utc)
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
            flags = flags_for(get, endpoint, pr, rule, merged_at, records)
            if flags:
                # The PR list leaves merged_by empty on Gitea 1.27; the single-PR GET fills it (checked on #486).
                merged_by = (pr.get("merged_by") or {}).get("login")
                if not merged_by:
                    single = get(f"{endpoint}/pulls/{pr['number']}")
                    merged_by = ((single or {}).get("merged_by") or {}).get("login")
                flagged.append({
                    "repo": f"{args.owner}/{repo}",
                    "pr": pr["number"],
                    "merged_at": pr["merged_at"],
                    "merged_by": merged_by or "unknown",
                    "flags": flags,
                })
    return flagged


def main(argv=None, *, api=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--repos", required=True)
    parser.add_argument("--since", type=date.fromisoformat, required=True)
    parser.add_argument("--records", type=Path,
                        default=Path.home() / ".local/state/quality-framework/break-glass")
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
