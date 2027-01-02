"""Build and optionally send the counts-only QF weekly digest."""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
import fcntl
import fnmatch
import gzip
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
import urllib.request

try:
    from qf_switch import is_off
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from qf_switch import is_off


NA = "N/A (no data)"
NAME = r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
HOOK = re.compile(
    rf"([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}} [0-9]{{2}}:[0-9]{{2}}:[0-9]{{2}}) "
    rf"(BLOCKED|ALLOWED) ({NAME}) .*session=\S+"
)
META_PREFIX = "Meta-questions last week: "
META = re.compile(
    rf"{META_PREFIX}[0-9]+ in [0-9]+ sessions \([0-9]+\.[0-9]{{2}}/session\)"
    r"(?:; 4-week average [0-9]+\.[0-9]{2} — (?:up|down|flat))?\."
)
# QF f7 (PLAN 4.4). The review quota ledger stays in ci-qfgate's 0700 folder and is never read here. The row counts
# the QF-COUNT lines review.py prints into the gate job log; on any error it says "counts unavailable", never a zero.
CLOUD_CAP = 40
# Stage 2 review calls come from the QF-COUNT lines review.py prints into the gate job log (never the ledger).
REVIEW_REPOS = "config/qf-review-repos.txt"
MAX_REVIEW_JOBS = 200
MAX_LOG_BYTES = 4 * 1024 * 1024
REVIEW_EXEC = "exec python3 -I -B in/.quality/review/review.py --gate"
COUNT_LINE = re.compile(r"QF-COUNT v1 gate=(design|adversarial) reviewer=(local|cloud)")
JOB_URL = re.compile(r"/actions/runs/\d+/jobs/(\d+)$")
LOG_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}T[0-9:.]+Z ")
# Gate runs: commit statuses from the Gitea API, for the repos and contexts in config/qf-gate-contexts.txt.
GATE_CONTEXTS = "config/qf-gate-contexts.txt"
GATE_STATES = ("success", "failure", "error", "pending")
GITEA_PAGE_LIMIT = 50
MAX_GITEA_PAGES = 40


def iso_week(day):
    year, number, _ = day.isocalendar()
    return f"{year:04d}-W{number:02d}"


def week_start(value):
    if not re.fullmatch(r"[0-9]{4}-W[0-9]{2}", value):
        raise argparse.ArgumentTypeError("expected ISO week YYYY-Www")
    try:
        monday = date.fromisocalendar(int(value[:4]), int(value[-2:]), 1)
        monday - timedelta(days=7)
        monday + timedelta(days=7)
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError("invalid ISO week") from None
    return monday


def hook_log_paths(root: Path) -> list[Path]:
    current = root / "state/hook-blocks.log"
    paths = [current] if current.exists() else []
    paths.extend(
        archive for archive in current.parent.glob("hook-blocks.log.[0-9]*")
        if re.fullmatch(r"hook-blocks\.log\.\d{8}(-\d{6}-\d+)?", archive.name)
    )
    return sorted(paths)


def parse_hook(line):
    match = HOOK.fullmatch(line)
    if not match:
        raise ValueError
    timestamp, status, guard = match.groups()
    return datetime.fromisoformat(timestamp).timestamp(), status, guard


def parse_json(line):
    record = json.loads(line)
    return parse_timestamp(record["ts"]), record


def parse_timestamp(timestamp):
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp()
    if type(timestamp) not in (int, float) or not math.isfinite(timestamp):
        raise ValueError
    return timestamp


def parse_delegate(line, *, include_status_error=False):
    timestamp, record = parse_json(line)
    backend, ok = record["backend"], record["ok"]
    if not isinstance(backend, str) or not re.fullmatch(NAME, backend) or type(ok) is not bool:
        raise ValueError
    if include_status_error:
        return timestamp, backend, ok, not ok and record.get("error") == "status ERROR"
    return timestamp, backend, ok


def parse_workaround(line):
    timestamp, record = parse_json(line)
    hits = record["hits"]
    if type(hits) is not int or hits < 0:
        raise ValueError
    return timestamp, hits


def rotated_paths(path: Path) -> list[Path]:
    """A feed's rotation archives (scripts/rotate_state.py: <name>.YYYYMMDD[-HHMMSS].gz), oldest first, then the
    live file. Rotation copies then truncates, so archives and the live file never hold the same line."""
    pattern = re.compile(re.escape(path.name) + r"\.([0-9]{8})(?:-([0-9]{6}))?\.gz")
    archives = []
    for archive in path.parent.glob(path.name + ".*.gz"):
        match = pattern.fullmatch(archive.name)
        if match:
            archives.append((match.group(1), match.group(2) or "", archive))
    paths = [archive for _, _, archive in sorted(archives)]
    rotating = path.with_name(path.name + ".rotating")  # mid-rotation (rotate_state.rename_rotate): newer than archives
    if rotating.is_file():
        paths.append(rotating)
    if path.exists():
        paths.append(path)
    return paths


def read_rotated(path, parse, label, notes, *, stats=None):
    """read_feed over a feed's archives and its live file. Missing only when neither exists."""
    paths = rotated_paths(path)
    if not paths:
        notes.append(f"{label} feed missing.")
        return
    for each in paths:
        archive = each != path
        yield from read_feed(each, parse, f"{label} archive {each.name}" if archive else label, notes,
                             stats=stats, archive=archive)


def read_feed(path, parse, label, notes, *, stats=None, archive=False):
    # A bad archive is reported, but it doesn't mark the whole feed unavailable (feed_unavailable matches only
    # "feed missing." / "feed unreadable."): the live file and the other archives still count.
    warnings = 0
    try:
        with (gzip.open(path, "rb") if path.name.endswith(".gz") else path.open("rb")) as feed:
            for raw in feed:
                if stats is not None:
                    stats["lines"] += 1
                try:
                    yield parse(raw.decode("utf-8").rstrip("\r\n"))
                except (ValueError, TypeError, KeyError, OverflowError, OSError, RecursionError):
                    warnings += 1
    except FileNotFoundError:
        notes.append(f"{label} feed missing.")
    except (OSError, EOFError):  # EOFError: a .gz archive cut short (rotation killed mid-write)
        notes.append(f"{label} unreadable (skipped)." if archive else f"{label} feed unreadable.")
    if stats is not None:
        stats["invalid"] = stats.get("invalid", 0) + warnings  # summed when one feed spans several files
    if warnings:
        notes.append(f"{label} parse warnings ({warnings}).")


def counts(rows):
    return ", ".join(f"{name} {count}" for name, count in rows) or "0"


def parse_sequence(output):
    total, flagged = map(int, re.search(
        r"^- \*\*Events\*\*: ([0-9]+), \*\*Flagged\*\*: ([0-9]+)$", output, re.M
    ).groups())
    section = output.split("\n## Counts Per Guard\n", 1)[1].split("\n## Flagged IDs\n", 1)[0]
    guards = {}
    events = 0
    for line in section.splitlines():
        if not line or line in ("| Guard | Total | Flagged |", "| --- | ---: | ---: |"):
            continue
        guard, size, hits = re.fullmatch(rf"\| ({NAME}) \| ([0-9]+) \| ([0-9]+) \|", line).groups()
        if guard in guards or int(hits) > int(size):
            raise ValueError
        guards[guard] = int(hits)
        events += int(size)
    if events != total or sum(guards.values()) != flagged:
        raise ValueError
    return flagged, guards


def parse_sudo(output):
    hits, unexcused = (
        int(re.search(rf"^{label}: ([0-9]+)$", output, re.M)[1])
        for label in ("Total hits", "Total unexcused")
    )
    if unexcused > hits:
        raise ValueError
    return hits, unexcused


def parse_meta(output):
    line = output.rstrip("\r\n")
    if line == META_PREFIX + "no sessions.":
        return None
    if not META.fullmatch(line):
        raise ValueError
    return line


def report(root, env, script, args, parse, label, notes, inputs_available=True):
    if not inputs_available or not (root / "scripts" / script).is_file():
        notes.append(f"{label} feed missing.")
        return None
    try:
        result = subprocess.run(
            [sys.executable, str(root / "scripts" / script), *args],
            cwd=root, env=env, capture_output=True, timeout=300, check=True,
        )
    except subprocess.TimeoutExpired:
        notes.append(f"{label} timed out.")
        return None
    except (OSError, subprocess.CalledProcessError):
        notes.append(f"{label} failed.")
        return None
    try:
        value = parse(result.stdout.decode("utf-8"))
    except (ValueError, AttributeError, IndexError, TypeError):
        notes.append(f"{label} parse warnings (1).")
        return None
    if value is None:
        notes.append(f"{label} found no sessions.")
    return value


def break_glass_records(directory, start, end, notes):
    count = 0
    warnings = 0
    try:
        for path in directory.iterdir():
            if path.suffix != ".json":
                continue
            try:
                if path.is_file() and start <= path.stat().st_mtime < end:
                    count += 1
            except OSError:
                warnings += 1
    except FileNotFoundError:
        notes.append("Break-glass record directory missing.")
        return NA
    except OSError:
        notes.append("Break-glass record directory unreadable.")
        return NA
    if warnings:
        notes.append(f"Break-glass parse warnings ({warnings}).")
    return str(count)


def review_repos(root):
    """{repo: from-date (epoch)} from config/qf-review-repos.txt, or None if the file is missing."""
    try:
        lines = (root / REVIEW_REPOS).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    out = {}
    for line in lines:
        line = line.split("#", 1)[0].strip()
        match = re.fullmatch(r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\s+from=(\d{4}-\d{2}-\d{2})", line)
        if match:
            out[match[1]] = datetime.strptime(match[2], "%Y-%m-%d").timestamp()
    return out


def gitea_text(base, token, path, limit):
    """GET a text body, at most `limit` bytes; a larger body raises ValueError."""
    request = urllib.request.Request(f"{base}/api/v1{path}", headers={"Authorization": f"token {token}"})
    with urllib.request.urlopen(request, timeout=15) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError(f"log over {limit // (1024 * 1024)} MiB")
    return body.decode("utf-8", "replace")


def count_review_log(text):
    """(Counter of (gate, reviewer), review step found?) for one job log. Only output lines of a step whose
    script runs review.py count, and only exact QF-COUNT lines; a forged echo elsewhere is ignored."""
    tally, found = Counter(), False
    in_script = review_step = False
    for raw in text.splitlines():
        line = LOG_PREFIX.sub("", raw, count=1)
        if line.startswith("::group::"):
            in_script, review_step = True, False
        elif line.startswith("::endgroup::"):
            in_script = False
        elif in_script:
            if REVIEW_EXEC in line:
                review_step = found = True
        elif review_step and (match := COUNT_LINE.fullmatch(line)):
            tally[(match[1], match[2])] += 1
    return tally, found


def review_calls(root, start, end, notes):
    """Stage 2 reviewer calls this week, from QF-COUNT lines in the QF review gate job logs."""
    repos = review_repos(root)
    if repos is None:
        return f"not configured ({REVIEW_REPOS} not found)"
    started = {repo: since for repo, since in repos.items() if since < end}
    if not started:
        return "counts not started"
    settings = gitea_settings(root)
    if settings is None:
        notes.append("Stage 2 review calls: no Gitea URL or token.")
        return "counts unavailable"
    jobs = []
    for repo, since in sorted(started.items()):
        low, ids = max(start, since), set()
        try:
            pulls = gitea_pages(
                *settings,
                f"/repos/{repo}/pulls?state=all&sort=recentupdate&limit={GITEA_PAGE_LIMIT}",
                stop=lambda page: parse_when(page[-1]["updated_at"]) < low,
            )
            for sha in sorted({pr["head"]["sha"] for pr in pulls if parse_when(pr["updated_at"]) >= low}):
                for status in gitea_pages(*settings, f"/repos/{repo}/commits/{sha}/statuses?limit={GITEA_PAGE_LIMIT}"):
                    match = JOB_URL.search(status.get("target_url") or "")
                    if (match and fnmatch.fnmatchcase(status["context"], "QF review / *")
                            and low <= parse_when(status["created_at"]) < end):
                        ids.add(int(match[1]))
        except (OSError, ValueError, KeyError, TypeError) as error:
            notes.append(f"Stage 2 review calls ({repo}): Gitea API failed ({type(error).__name__}).")
            return "counts unavailable"
        jobs += [(repo, job) for job in sorted(ids)]
    if len(jobs) > MAX_REVIEW_JOBS:
        notes.append(f"Stage 2 review calls: {len(jobs)} gate jobs this week, over the {MAX_REVIEW_JOBS} cap.")
        return f"counts unavailable (over {MAX_REVIEW_JOBS} jobs)"
    tally = Counter()
    for repo, job in jobs:
        try:
            counted, found = count_review_log(gitea_text(*settings, f"/repos/{repo}/actions/jobs/{job}/logs",
                                                         MAX_LOG_BYTES))
        except (OSError, ValueError, UnicodeError) as error:
            detail = str(error) if isinstance(error, ValueError) else type(error).__name__
            notes.append(f"Stage 2 review calls ({repo}): Gitea API failed ({detail}).")
            return "counts unavailable"
        if not found:
            notes.append(f"Stage 2 review calls ({repo}): review step not found in job {job} (log format changed?).")
        tally.update(counted)
    local = tally[("design", "local")] + tally[("adversarial", "local")]
    cloud = tally[("design", "cloud")] + tally[("adversarial", "cloud")]
    since = datetime.fromtimestamp(min(started.values())).strftime("%Y-%m-%d")
    return f"{local} local, {cloud} cloud (counts from {since}; {CLOUD_CAP}/week cloud cap)"


def gitea_settings(root):
    """(base URL, token) for the Gitea API, or None. Tests set QF_DIGEST_GITEA_URL / _TOKEN."""
    base, token = os.environ.get("QF_DIGEST_GITEA_URL"), os.environ.get("QF_DIGEST_GITEA_TOKEN")
    if base and token:
        return base.rstrip("/"), token
    try:
        url = subprocess.run(["git", "-C", str(root), "config", "--get", "remote.origin.url"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        match = re.match(r"(https?)://(?:[^@/]+@)?([^/]+)/", url)
        if not match:
            return None
        config = Path(os.environ.get("QF_ONBOARD_CONFIG") or root / "config/qf-onboard.toml")
        try:
            settings = tomllib.loads(config.read_text())
        except FileNotFoundError:
            settings = {}
        if "drift_token" in settings:
            token_file = Path(settings["drift_token"]).expanduser()
            if not token_file.is_file():
                return None
            with token_file.open() as stream:
                token = stream.readline().strip()
            return (f"{match[1]}://{match[2]}", token) if token else None
        fill = subprocess.run(["git", "credential", "fill"], capture_output=True, text=True, timeout=10,
                              input=f"protocol={match[1]}\nhost={match[2]}\n\n",
                              env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        token = next((line[9:] for line in fill.stdout.splitlines() if line.startswith("password=")), "")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, RuntimeError):
        return None
    return (f"{match[1]}://{match[2]}", token) if token else None


def gitea_get(base, token, path):
    request = urllib.request.Request(f"{base}/api/v1{path}", headers={"Authorization": f"token {token}"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def gitea_pages(base, token, path, stop=None, max_pages=MAX_GITEA_PAGES):
    """Fetch paginated Gitea list endpoints up to max_pages, optionally stopping early."""
    sep = "&" if "?" in path else "?"
    prefix = path if "limit=" in path else f"{path}{sep}limit={GITEA_PAGE_LIMIT}"
    items = []
    for page in range(1, max_pages + 1):
        chunk = gitea_get(base, token, f"{prefix}&page={page}")
        if not isinstance(chunk, list):
            raise TypeError(f"expected list from {path}, got {type(chunk).__name__}")
        items.extend(chunk)
        if len(chunk) < GITEA_PAGE_LIMIT or (stop is not None and stop(chunk)):
            return items
    raise ValueError(f"pagination cap ({max_pages} pages) reached for {path}")


def gate_contexts(root):
    """{repo: [context patterns]} from config/qf-gate-contexts.txt, or None if the file is missing."""
    try:
        lines = (root / GATE_CONTEXTS).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    out = {}
    for line in lines:
        line = line.split("#", 1)[0].rstrip()
        if "\t" in line:
            repo, pattern = (part.strip() for part in line.split("\t", 1))
            if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) and pattern:
                out.setdefault(repo, []).append(pattern)
    return out


def parse_when(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def gate_classifications(root, notes):
    classes = {}
    for number, line in enumerate(read_lines(root / "state/qf-gate-failures.tsv"), 1):
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("\t")
        if (len(fields) != 4 or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", fields[0])
                or not re.fullmatch(r"[a-fA-F0-9]{12}", fields[1])
                or fields[2] not in ("real", "false", "test") or not fields[3].strip()):
            notes.append(f"Invalid gate classification on line {number}.")
            continue
        classes[fields[0], fields[1].lower()] = fields[2]
    return classes


def gate_failure_counts(repo, failures, classes, notes):
    tally, false_prs = Counter(), set()
    for number, sha, context in sorted(failures):
        kind = classes.get((repo, sha))
        tally[kind] += 1
        if kind == "false":
            false_prs.add(number)
        elif kind is None and tally[None] <= 20:
            notes.append(f"Unclassified gate failure: {repo}#{number} {sha} ({context})")
    if tally[None] > 20:
        notes.append(f"and {tally[None] - 20} more")
    return (f"{len(failures)} failed heads: {tally['real']} real, {tally['false']} false "
            f"({len(false_prs)} PRs), {tally['test']} test, {tally[None]} UNCLASSIFIED")


def failed_task_heads(base, token, repo, start):
    """Find candidate PR heads, allowing a day for jobs to finish."""
    path = f"/repos/{repo}/actions/tasks"
    heads = defaultdict(set)
    seen = 0
    for page in range(1, MAX_GITEA_PAGES + 1):
        data = gitea_get(base, token, f"{path}?limit={GITEA_PAGE_LIMIT}&page={page}")
        tasks, total = data["workflow_runs"], data["total_count"]
        if not isinstance(tasks, list) or type(total) is not int or total < 0:
            raise TypeError("invalid Actions task page")
        seen += len(tasks)
        if seen > total or (not tasks and seen < total):
            raise ValueError("incomplete Actions task page")
        if not tasks:
            return heads
        for task in tasks:
            event, state = task["event"], task["status"]
            if not isinstance(event, str) or not isinstance(state, str):
                raise TypeError("invalid Actions task")
            created = parse_when(task["created_at"])
            if event == "pull_request" and state == "failure":
                match = re.fullmatch(r"#([0-9]+)", task["head_branch"])
                if match:
                    sha = task["head_sha"]
                    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
                        raise ValueError("invalid task SHA")
                    heads[sha].add(int(match[1]))
        if seen == total or created < start - 86400:
            return heads
    raise ValueError(f"pagination cap ({MAX_GITEA_PAGES} pages) reached for {path}")


def gate_runs(root, start, end, notes):
    """Count latest gate statuses and retain failures even when a later run passes."""
    repos = gate_contexts(root)
    if repos is None:
        return [("Gate runs", f"not configured ({GATE_CONTEXTS} not found)")]
    settings = gitea_settings(root)
    if settings is None:
        notes.append("Gate runs: no Gitea URL or token.")
        return [("Gate runs", NA)]
    classes = gate_classifications(root, notes)
    rows = []
    for repo, patterns in sorted(repos.items()):
        tally = Counter()
        failures = set()
        try:
            pulls = gitea_pages(
                *settings,
                f"/repos/{repo}/pulls?state=all&sort=recentupdate&limit={GITEA_PAGE_LIMIT}",
                stop=lambda page: parse_when(page[-1]["updated_at"]) < start,
            )
            heads = {pr["head"]["sha"] for pr in pulls if parse_when(pr["updated_at"]) >= start}
            candidates = failed_task_heads(*settings, repo, start)
            for sha in sorted(heads | candidates.keys()):
                latest = {}
                for status in gitea_pages(*settings, f"/repos/{repo}/commits/{sha}/statuses?limit={GITEA_PAGE_LIMIT}"):
                    context, when = status["context"], parse_when(status["created_at"])
                    if not isinstance(context, str) or not isinstance(status["status"], str):
                        raise TypeError("invalid commit status")
                    if not (start <= when < end and any(fnmatch.fnmatchcase(context, p) for p in patterns)):
                        continue
                    if status["status"] in ("failure", "error"):
                        for number in candidates.get(sha, ()):
                            failures.add((number, sha[:12].lower(), context))
                    if context not in latest or when > latest[context][0]:
                        latest[context] = (when, status["status"])
                if sha in heads:
                    tally.update(state for _, state in latest.values())
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
            notes.append(f"Gate runs ({repo}): Gitea API failed ({type(error).__name__}).")
            rows.append((f"Gate runs ({repo})", NA))
            continue
        total = sum(tally.values())
        parts = ", ".join(f"{tally[s]} {s}" for s in GATE_STATES if tally[s])
        rows.append((f"Gate runs ({repo})", f"{total} runs" + (f": {parts}" if parts else "")))
        if failures:
            rows.append((f"Gate failures ({repo})", gate_failure_counts(repo, failures, classes, notes)))
    return rows


def build_digest(root, home, monday, week, digest_path):
    stop = monday + timedelta(days=7)
    previous, start, end = (
        datetime.combine(day, time.min).timestamp()
        for day in (monday - timedelta(days=7), monday, stop)
    )
    notes = []
    rows = []
    state = root / "state"
    hook_path = state / "hook-blocks.log"
    current, prior = Counter(), Counter()
    before = len(notes)
    paths = hook_log_paths(root)
    if not paths:
        notes.append("Hook blocks feed missing.")
    # Rotation moves the log, so rows can be combined without deduplication.
    for path in paths:
        # Archives get their file named, so old unparsed lines aren't read as this week's.
        label = "Hook blocks" if path == hook_path else f"Hook blocks archive {path.name}"
        for ts, status, guard in read_feed(path, parse_hook, label, notes, archive=path != hook_path):
            if status == "BLOCKED":
                if start <= ts < end:
                    current[guard] += 1
                elif previous <= ts < start:
                    prior[guard] += 1

    top = sorted(current.items(), key=lambda item: (-item[1], item[0]))[:3]
    top_text = NA if feed_unavailable(notes, before) else counts(top)
    rows.append(("Top guards by blocks", top_text))
    for guard in sorted(current.keys() | prior.keys()):
        delta = current[guard] - prior[guard]
        rows.append((f"Guard blocks ({guard})",
                     f"{current[guard]} this week, {prior[guard]} previous week, {delta:+d} change"))

    backends = defaultdict(Counter)
    before = len(notes)
    for ts, backend, ok in read_rotated(state / "delegate.jsonl", parse_delegate, "Delegate", notes):
        if start <= ts < end:
            backends[backend][ok] += 1
    ok = sum(c[True] for c in backends.values())
    failed = sum(c[False] for c in backends.values())
    delegate = NA if feed_unavailable(notes, before) else delegate_counts(ok, failed)
    rows.append(("Delegate totals", delegate))
    rows.extend((f"Delegate ({name})", delegate_counts(c[True], c[False]))
                for name, c in sorted(backends.items()))
    rows.append(("Stage 2 review calls", review_calls(root, start, end, notes)))
    rows.extend(gate_runs(root, start, end, notes))

    entries = hits = 0
    before = len(notes)
    for ts, n in read_rotated(home / ".claude/state/workaround-scan.jsonl", parse_workaround,
                           "Workaround scan", notes):
        if start <= ts < end:
            entries += 1
            hits += n
    scan = NA if feed_unavailable(notes, before) else f"{entries} lines, {hits} hits"
    rows.append(("Workaround scan", scan))

    env = dict(os.environ, HOME=str(home))
    projects = (home / ".claude/projects").is_dir()
    replay = ["replay", "--days", "7"]
    sequence = report(root, env, "workaround_seq_report.py", replay, parse_sequence,
                      "Sequence replay", notes, projects and hook_path.is_file())
    sudo = report(root, env, "sudo_handoff_report.py", replay, parse_sudo,
                  "Sudo replay", notes, projects)
    meta = report(root, env, "meta_questions.py", ["--line", "--now", stop.isoformat()],
                  parse_meta, "Meta-questions", notes, projects)
    seq_total = NA if sequence is None else str(sequence[0])
    rows.append(("Sequence flags (rolling 7 days)", seq_total))
    if sequence is not None:
        rows.extend((f"Sequence flags ({guard})", str(n)) for guard, n in sorted(sequence[1].items()))
    rows.append(("Sudo handoffs (rolling 7 days)", NA if sudo is None else
                 f"{sudo[0]} hits, {sudo[1]} unexcused"))
    rows.append(("Meta-questions", meta or NA))
    records = home / ".local/state/quality-framework/break-glass"
    rows.append(("Break-glass records", break_glass_records(records, start, end, notes)))

    markdown = [f"# QF weekly digest {week}", "", "| Metric | Count |", "| --- | --- |"]
    markdown.extend(f"| {label} | {value} |" for label, value in rows)
    markdown.extend(["", f"Rate limits crossed (last run): {rate_limits_summary(state)}",
                     "", "## Notes", ""])
    markdown.extend(f"- {note}" for note in notes)
    markdown.append("- Sequence and sudo replays cover the rolling 7 days before the run.")
    summary = [
        f"QF weekly digest {week}",
        f"Top guards: {top_text}",
        f"Delegate: {delegate}",
        f"Workaround hits: {NA if scan == NA else hits}",
        f"Sequence flags: {seq_total}",
        f"Unexcused sudo handoffs: {NA if sudo is None else sudo[1]}",
        meta or f"Meta-questions: {NA}",
    ]
    path_line = str(digest_path).replace("\n", r"\n").replace("\r", r"\r")
    # Keep the file path when the summary text needs shortening.
    if len(path_line) >= 3500:
        path_line = "…" + path_line[-3498:]
    body = "\n".join(summary)
    budget = 3499 - len(path_line)
    if len(body) > budget:
        body = body[:max(0, budget - 1)] + ("…" if budget else "")
    return "\n".join(markdown) + "\n", f"{body}\n{path_line}"


def rate_limits_summary(state):
    try:
        latest = json.loads((state / "qf-rate-limits/latest.json").read_text(encoding="utf-8"))
        rows = latest["limits"]
        if not isinstance(rows, list):
            return NA
        crossed = []
        for row in rows:
            limit, name = row["limit"], row["name"]
            if row["crossed"] is True and re.fullmatch(r"L[1-5]", limit) and re.fullmatch(NAME, name):
                label = f"{limit} {name}"
                if limit == "L5" and row.get("validated") is not True:
                    label += " (unvalidated classifier)"
                crossed.append(label)
        return ", ".join(crossed) or ("None" if any(row["current"] is not None for row in rows) else NA)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return NA


def feed_unavailable(notes, before):
    return any(note.endswith(("feed missing.", "feed unreadable.")) for note in notes[before:])


def delegate_counts(ok, failed):
    return f"{ok + failed} calls, {ok} ok, {failed} failed"


def atomic_write(path, content):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete=False) as output:
        temp_path = Path(output.name)
        try:
            with output:
                output.write(content)
            os.replace(temp_path, path)
        finally:
            temp_path.unlink(missing_ok=True)


def call_alert(root, home, alert, message):
    return subprocess.run(
        [alert, message], cwd=root, env=dict(os.environ, HOME=str(home)),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
        timeout=300,  # the caller holds a lock that the next run waits for
    )


@contextmanager
def locked(path):
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_lines(path):
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []


def send_digest(root, home, out_dir, week, summary, force):
    marker = home / ".local/state/quality-framework/digest-sent.txt"
    with locked(out_dir / ".send.lock"):
        marker.parent.mkdir(parents=True, exist_ok=True)
        sent = read_lines(marker)
        if week in sent and not force:
            return 0
        alert = os.environ.get("QF_DIGEST_ALERT") or str(root / "scripts/qf-alert.sh")
        result = call_alert(root, home, alert, summary)
        message = result.stdout.strip()
        print(message or f"FAIL alert exited {result.returncode}")
        if result.returncode or "SENT" not in message.splitlines():  # a warning beside it isn't a failed send
            return 1
        with marker.open("a", encoding="utf-8") as file:
            file.write(week + "\n")
    return 0


def cron_line(root):
    # Cron interprets unescaped percent signs before invoking the shell.
    script, log = (shlex.quote(str(root / path)).replace("%", r"\%") for path in
                   ("scripts/qf_weekly_digest.py", "state/qf-weekly-digest.log"))
    return (f"7 6 * * 1 PATH=/usr/local/bin:/usr/bin:/bin python3 {script} "
            f">> {log} 2>&1 # qf-weekly-digest")


def install_cron(line, tag="qf-weekly-digest"):
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    if result.returncode and "no crontab for " not in result.stderr:
        raise OSError("could not read crontab")
    current = result.stdout
    if any(job.rstrip().endswith(f"# {tag}") for job in current.splitlines()):
        print("cron line already present")
        return
    if current and not current.endswith("\n"):
        current += "\n"
    subprocess.run(["crontab", "-"], input=current + line + "\n", text=True, check=True)
    print(f"cron line added: {line}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week", type=week_start, metavar="YYYY-Www")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--home", type=Path, default=Path.home())
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--force-send", action="store_true")
    cron = parser.add_mutually_exclusive_group()
    cron.add_argument("--install-cron", action="store_true")
    cron.add_argument("--print-cron", action="store_true")
    args = parser.parse_args(argv)

    try:
        root, home = args.root.resolve(), args.home.resolve()
        if args.print_cron:
            print(cron_line(root))
            return 0
        if args.install_cron:
            install_cron(cron_line(root))
            return 0
        if is_off("qf-weekly-digest", root):
            print("switched off by state/disabled-features (qf-weekly-digest)")
            return 0

        today = date.today()
        monday = args.week or today - timedelta(days=today.weekday() + 7)
        week = iso_week(monday)
        out_dir = (args.out_dir or root / "state/qf-weekly-digest").resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{week}.md"
        content, summary = build_digest(root, home, monday, week, path)
        atomic_write(path, content)
        atomic_write(out_dir / "latest.md", content)
        print(path, flush=True)
        if args.send or args.force_send:
            return send_digest(root, home, out_dir, week, summary, args.force_send)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"QF weekly digest failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
