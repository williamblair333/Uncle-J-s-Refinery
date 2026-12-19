#!/usr/bin/env python3
"""Measure the Stage 1 pass thresholds that no other source records (PLAN.md:160-169).

Two steps, so the numbers can be re-rendered without a token:

  pull    read-only Gitea API calls -> one JSON cache file (merged PRs + every commit status on their head)
  report  cache + local logs -> a Markdown table with sources (no network, no token)

T3 "added wait per PR under 10 minutes". For each PR merged in the window, in a repo whose default-branch
protection requires a QF context, on the merged head commit:
  gate_done   = the last terminal status (success/failure/error) across the QF contexts
  gate_start  = the first status of that final run (statuses after the previous terminal one)
  ci_done     = the last terminal status across the plain (non-QF) contexts, if any
  gate_time   = gate_done - gate_start
  added_wait  = gate_done - max(ci_done, gate_start), at least 0; equals gate_time when the repo has no plain CI.
Added wait is how long the merge waited for the QF gate beyond the CI it would have waited for anyway.

T5 "spore's build attempts within budget": the run log's START/DONE pairs for the image-build step (default
id QFSPORE1), plus the "Image built in N min." line inside each, and spore's timings.json `build` stage records.

T4 proxy: William's minutes on QF steps from run-log START/DONE pairs per ISO week (spore build steps excluded).

The token comes from QF_MEASURE_TOKEN, then --token-file, then `git credential fill` for the host. Only GET
requests are sent, over https only, without following redirects. After X3 the credential helper holds no Gitea
password, so pass a token then. It needs read access to the repos and to their branch protections, which Gitea
may restrict to repo admins: a 403 there shows up as a per-repo pull error.
"""
from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Iterable

DEFAULT_BASE = "https://gitea.home.arpa"
DEFAULT_SINCE = "2026-12-07T16:27:26Z"  # spore main started requiring the QF gate (LOG.md:765)
DEFAULT_CACHE_DIR = Path.home() / ".local/state/quality-framework/stage1-measure"
DEFAULT_RUN_LOG = Path.home() / ".local/state/quality-framework/william-run.log"
DEFAULT_TIMINGS = Path.home() / ".local/state/spore/builds/usb-mtw2-2026-11/timings.json"
TERMINAL = {"success", "failure", "error", "warning"}
ALWAYS_PULL = ("bill/Uncle-J-s-Refinery",)
TOKEN_SHAPE = re.compile(r"^[A-Za-z0-9._~+/=-]+$")


class MeasureError(Exception):
    """A failure to report in one line, without a traceback."""


# ---------- time helpers ----------

def parse_ts(value: str) -> datetime:
    """ISO-8601 with Z or an offset -> aware UTC datetime."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"timestamp without a zone: {value}")
    return dt.astimezone(timezone.utc)


def minutes(delta: timedelta) -> float:
    return delta.total_seconds() / 60.0


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile (no interpolation): the smallest value with at least pct% at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[rank - 1]


def median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


# ---------- T3: commit statuses ----------

def is_gate_context(context: str) -> bool:
    """QF contexts start with 'QF ' (also after an 'owner/repo: ' prefix). 'break-glass' is a marker, not a gate."""
    name = context.split(": ", 1)[1] if ": " in context else context
    return name.startswith("QF ")


def is_marker_context(context: str) -> bool:
    return context == "break-glass"


def final_run(events: list[dict]) -> dict | None:
    """The last finished run of one context: {start, end, state, reruns}, or None if it never finished."""
    ordered = sorted(events, key=lambda e: parse_ts(e["created_at"]))
    terminal_idx = [i for i, e in enumerate(ordered) if e["status"] in TERMINAL]
    if not terminal_idx:
        return None
    last = terminal_idx[-1]
    prev = terminal_idx[-2] if len(terminal_idx) > 1 else -1
    first_of_run = ordered[prev + 1]
    return {
        "start": parse_ts(first_of_run["created_at"]),
        "end": parse_ts(ordered[last]["created_at"]),
        "state": ordered[last]["status"],
        "reruns": len(terminal_idx) - 1,
    }


def pr_wait(pr: dict) -> dict:
    """T3 figures for one merged PR from its head-commit statuses."""
    by_context: dict[str, list[dict]] = defaultdict(list)
    merged_at = parse_ts(pr["merged_at"])
    for status in pr.get("statuses") or []:
        if parse_ts(status["created_at"]) <= merged_at:  # runs after the merge did not delay it
            by_context[status["context"]].append(status)
    gate_runs, ci_runs, unfinished = {}, {}, []
    for context, events in by_context.items():
        if is_marker_context(context):
            continue
        run = final_run(events)
        if run is None:
            unfinished.append(context)
            continue
        (gate_runs if is_gate_context(context) else ci_runs)[context] = run
    row: dict[str, Any] = {
        "number": pr["number"],
        "merged_at": pr["merged_at"],
        "break_glass": "break-glass" in by_context,
        "gate_contexts": sorted(gate_runs),
        "unfinished": sorted(unfinished),
        "reruns": sum(r["reruns"] for r in gate_runs.values()),
        "open_to_merge_min": round(minutes(parse_ts(pr["merged_at"]) - parse_ts(pr["created_at"])), 2),
    }
    if not gate_runs:
        row["status"] = "no_gate_status"
        return row
    gate_start = min(r["start"] for r in gate_runs.values())
    gate_done = max(r["end"] for r in gate_runs.values())
    ci_done = max((r["end"] for r in ci_runs.values()), default=None)
    base = max(ci_done, gate_start) if ci_done else gate_start
    row.update(
        status="measured",
        gate_state=",".join(sorted({r["state"] for r in gate_runs.values()})),
        gate_time_min=round(minutes(gate_done - gate_start), 2),
        added_wait_min=round(max(0.0, minutes(gate_done - base)), 2),
        has_plain_ci=bool(ci_runs),
    )
    return row


def summarize(values: list[float]) -> dict:
    return {
        "count": len(values),
        "median": median(values),
        "p90": percentile(values, 90),
        "max": max(values) if values else None,
        "over_10": sum(1 for v in values if v >= 10),
    }


def t3_rows(cache: dict, since: datetime) -> dict[str, dict]:
    """Per repo whose protection requires a QF context: the per-PR rows and the summaries."""
    out = {}
    for repo, data in sorted(cache.get("repos", {}).items()):
        if not any(is_gate_context(c) for c in data.get("required_contexts") or []):
            continue
        rows = [pr_wait(pr) for pr in data.get("merged_prs") or [] if parse_ts(pr["merged_at"]) >= since]
        # A gate that ended red was bypassed (break-glass), not waited for: listed, not in the wait figures.
        measured = [r for r in rows if r["status"] == "measured" and r["gate_state"] == "success"]
        out[repo] = {
            "rows": rows,
            "added_wait": summarize([r["added_wait_min"] for r in measured]),
            "gate_time": summarize([r["gate_time_min"] for r in measured]),
            "no_gate_status": [r["number"] for r in rows if r["status"] == "no_gate_status"],
            "gate_not_green": [r["number"] for r in rows
                               if r["status"] == "measured" and r["gate_state"] != "success"],
            "break_glass": [r["number"] for r in rows if r["break_glass"]],
            "reruns": sum(r["reruns"] for r in measured),
        }
    return out


# ---------- T5 / T4: run log and timings ----------

RUN_LINE = re.compile(
    r"^=== (?P<kind>START|DONE) (?P<id>[A-Z][A-Z0-9_]*)(?P<rest>.*?) ?"
    r"(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:?\d{2})?)\s*$"
)
IMAGE_BUILT = re.compile(r"Image built in (?P<min>\d+(?:\.\d+)?) min")


def parse_run_log(lines: Iterable[str], tz: tzinfo | None = None) -> list[dict]:
    """START/DONE pairs (run-log times are local wall time in `tz`). A START with no DONE stays end=None."""
    steps: list[dict] = []
    current: dict[str, dict] = {}
    last_step: dict | None = None
    for line in lines:
        line = line.rstrip("\n")
        match = RUN_LINE.match(line)
        if not match:
            built = IMAGE_BUILT.search(line)
            if built and last_step is not None and last_step["end"] is None:
                last_step["image_built_min"] = float(built.group("min"))
            continue
        stamp = datetime.fromisoformat(match.group("ts").replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            # tz=None: the host's zone rules for that date (DST-correct); a fixed tz for tests.
            stamp = stamp.astimezone() if tz is None else stamp.replace(tzinfo=tz)
        when = stamp.astimezone(timezone.utc)
        step_id = match.group("id")
        if match.group("kind") == "START":
            step = {"id": step_id, "start": when, "end": None, "rc": None, "result": "open", "image_built_min": None}
            steps.append(step)
            current[step_id] = step
            last_step = step
        else:
            step = current.pop(step_id, None)
            if step is None:
                continue
            rc = re.search(r"rc=(\d+)", match.group("rest"))
            step.update(end=when, rc=int(rc.group(1)) if rc else None, result=match.group("rest").strip())
    return steps


def t5_attempts(steps: list[dict], since: datetime, build_id: str, budget_min: float) -> list[dict]:
    rows = []
    for step in steps:
        if step["id"] != build_id or step["start"] < since:
            continue
        span = round(minutes(step["end"] - step["start"]), 1) if step["end"] else None
        judged = step["image_built_min"] if step["image_built_min"] is not None else span
        rows.append({
            "start": step["start"].isoformat(),
            "span_min": span,
            "image_built_min": step["image_built_min"],
            "rc": step["rc"],
            "result": step["result"],
            "within_budget": None if judged is None else judged <= budget_min,
        })
    return rows


def t5_timings(records: list[dict], since: datetime) -> list[dict]:
    """`build` records in the window; malformed records are skipped, not fatal."""
    rows = []
    for rec in records if isinstance(records, list) else []:
        if not isinstance(rec, dict) or rec.get("stage") != "build":
            continue
        try:
            finished = parse_ts(rec["finished"])
            build_min = round(float(rec["seconds"]) / 60.0, 1)
        except (KeyError, TypeError, ValueError):
            continue
        if finished < since:
            continue
        rows.append({"finished": finished.isoformat(), "build_min": build_min,
                     "tool_commit": str(rec.get("tool_commit") or "")[:12]})
    return rows


def t4_week_minutes(steps: list[dict], since: datetime, exclude: re.Pattern) -> dict[str, dict]:
    """Closed QF*/AT* steps per ISO week; unclosed starts are counted, not summed."""
    weeks: dict[str, dict] = defaultdict(lambda: {"minutes": 0.0, "steps": 0, "unclosed": 0})
    for step in steps:
        if step["start"] < since or exclude.search(step["id"]) or not step["id"].startswith(("QF", "AT")):
            continue
        year, week, _ = step["start"].isocalendar()
        bucket = weeks[f"{year}-W{week:02d}"]
        if step["end"] is None:
            bucket["unclosed"] += 1
            continue
        bucket["minutes"] += minutes(step["end"] - step["start"])
        bucket["steps"] += 1
    return {k: {**v, "minutes": round(v["minutes"], 1)} for k, v in sorted(weeks.items())}


# ---------- pull (network, read-only) ----------

def resolve_token(token_file: Path | None, base_url: str) -> tuple[str, str]:
    """(token, source name). Raises MeasureError with a plain message when nothing resolves."""
    def checked(token: str, source: str) -> tuple[str, str]:
        if not TOKEN_SHAPE.match(token):
            raise MeasureError(f"token from {source} is not a single printable line")
        return token, source

    env = os.environ.get("QF_MEASURE_TOKEN", "").strip()
    if env:
        return checked(env, "QF_MEASURE_TOKEN")
    if token_file:
        try:
            text = token_file.read_text().strip()
        except OSError as exc:
            raise MeasureError(f"cannot read --token-file {token_file}: {exc.strerror}") from None
        if text:
            return checked(text, f"--token-file {token_file}")
    host = urllib.parse.urlsplit(base_url)
    try:
        proc = subprocess.run(
            ["git", "credential", "fill"],
            input=f"protocol={host.scheme}\nhost={host.netloc}\n\n",
            capture_output=True, text=True, timeout=20,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": ""},
        )
        fields = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
        if proc.returncode == 0 and fields.get("password"):
            return checked(fields["password"], "git credential fill")
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise MeasureError(
        "no Gitea token: set QF_MEASURE_TOKEN or pass --token-file (a read-only token is enough); "
        "`git credential fill` had none. `report` works from the cache without a token."
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # never resend the Authorization header elsewhere
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class Gitea:
    def __init__(self, base_url: str, token: str):
        if urllib.parse.urlsplit(base_url).scheme != "https":
            raise MeasureError(f"--base-url must be https (got {base_url})")
        self.base = base_url.rstrip("/") + "/api/v1"
        self.token = token
        self.calls = 0

    def get(self, path: str) -> Any:
        req = urllib.request.Request(self.base + path, method="GET",
                                     headers={"Authorization": f"token {self.token}", "Accept": "application/json"})
        self.calls += 1
        # Messages name the path and the error class only: an exception's text can quote request headers.
        try:
            with _OPENER.open(req, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            raise MeasureError(f"GET {path}: HTTP {exc.code}") from None
        except urllib.error.URLError as exc:
            reason = exc.reason if isinstance(exc.reason, str) else type(exc.reason).__name__
            raise MeasureError(f"GET {path}: {reason}") from None
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise MeasureError(f"GET {path}: {type(exc).__name__}") from None

    def pages(self, path: str) -> list:
        """Every page. No early stop: an early stop trusts the server's sort order, and a wrong order would drop
        in-window PRs silently. A few hundred closed PRs per repo cost a few dozen GETs."""
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while True:
            batch = self.get(f"{path}{sep}limit=50&page={page}")
            if not batch:
                return out
            out.extend(batch)
            page += 1


def pull(api: Gitea, since: datetime, repos: list[str] | None) -> dict:
    cache: dict[str, Any] = {"pulled_at": datetime.now(timezone.utc).isoformat(), "base_url": api.base,
                             "since": since.isoformat(), "repos": {}, "errors": {}}
    names = repos or [r["full_name"] for r in api.pages("/user/repos")]
    for name in names:
        try:
            protections = api.get(f"/repos/{name}/branch_protections")
            required = [c for p in protections if p.get("enable_status_check")
                        for c in (p.get("status_check_contexts") or [])]
            if not required and name not in ALWAYS_PULL and not repos:
                continue
            prs = api.pages(f"/repos/{name}/pulls?state=closed")
            merged = []
            for pr in prs:
                if not pr.get("merged") or not pr.get("merged_at") or parse_ts(pr["merged_at"]) < since:
                    continue
                statuses = api.pages(f"/repos/{name}/commits/{pr['head']['sha']}/statuses")
                merged.append({
                    "number": pr["number"], "title": pr["title"], "created_at": pr["created_at"],
                    "merged_at": pr["merged_at"], "head_sha": pr["head"]["sha"],
                    "merge_commit_sha": pr.get("merge_commit_sha"),
                    "merged_by": (pr.get("merged_by") or {}).get("login"),
                    "statuses": [{k: s.get(k) for k in ("context", "status", "created_at", "updated_at", "target_url")}
                                 for s in statuses],
                })
            cache["repos"][name] = {"required_contexts": required, "merged_prs": merged}
        except (MeasureError, KeyError, TypeError, AttributeError) as exc:
            cache["errors"][name] = str(exc) if isinstance(exc, MeasureError) else f"bad API data: {type(exc).__name__}"
    return cache


def write_cache(cache: dict, cache_dir: Path) -> Path:
    """New timestamped 0600 file via a temp name; refuses to overwrite an existing cache."""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / f"gitea-pull-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')}.json"
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(cache, handle, indent=1)
        try:
            os.link(tmp, path)  # fails if path exists, unlike os.replace
        finally:
            os.unlink(tmp)
    except OSError as exc:
        raise MeasureError(f"cannot write cache in {cache_dir}: {exc.strerror or type(exc).__name__}") from None
    return path


# ---------- report ----------

def fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


def render(cache: dict, cache_path: Path, since: datetime, steps: list[dict] | None, run_log: Path,
           timings: list[dict] | None, timings_path: Path, build_id: str, budget_min: float) -> str:
    out = [f"# Stage 1 measurements: window from {since.isoformat()}, cache pulled {cache.get('pulled_at', '?')}", ""]
    out += ["## T3 added wait per merged PR (threshold: under 10 min)", "",
            f"Source: `{cache_path}` (Gitea commit statuses on each merged PR's head commit, up to its merge). "
            "Minutes. Measured = final gate run green; reruns = earlier gate runs on that commit.", ""]
    cache_since = cache.get("since")
    if cache_since and since < parse_ts(cache_since):
        out += [f"**Warning:** the cache holds PRs merged from {cache_since} only; the window asked for starts "
                f"{since.isoformat()}, so T3 covers part of it.", ""]
    out += ["| repo | merged | measured | added wait median | p90 | max | ≥10 min | gate time median | p90 "
            "| reruns | no gate status | gate not green | break-glass |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]

    def nums(numbers: list[int]) -> str:
        return ", ".join(f"#{n}" for n in numbers) or "—"

    for repo, data in t3_rows(cache, since).items():
        aw, gt = data["added_wait"], data["gate_time"]
        out.append(f"| {repo} | {len(data['rows'])} | {aw['count']} | {fmt(aw['median'])} | {fmt(aw['p90'])} | "
                   f"{fmt(aw['max'])} | {aw['over_10']} | {fmt(gt['median'])} | {fmt(gt['p90'])} | "
                   f"{data['reruns']} | {nums(data['no_gate_status'])} | {nums(data['gate_not_green'])} | "
                   f"{nums(data['break_glass'])} |")
    if cache.get("errors"):
        out += ["", "Pull errors: " + "; ".join(f"{k}: {v}" for k, v in sorted(cache["errors"].items()))]
    out += ["", f"## T5 spore build attempts (budget: {budget_min:g} min)", ""]
    if steps is None:
        out.append(f"Run log `{run_log}` not readable.")
    else:
        out += [f"Source: `{run_log}`, `{build_id}` START/DONE pairs; judged on 'Image built in N min' when present.",
                "", "| start (UTC) | span min | image built min | rc | within budget | result |",
                "|---|---|---|---|---|---|"]
        for row in t5_attempts(steps, since, build_id, budget_min):
            out.append(f"| {row['start']} | {fmt(row['span_min'])} | {fmt(row['image_built_min'])} | {row['rc']} | "
                       f"{row['within_budget']} | {row['result'][:80]} |")
    if timings is not None:
        out += ["", f"Source: `{timings_path}`, `build` stage records.", "",
                "| finished (UTC) | build min | tool commit |", "|---|---|---|"]
        for row in t5_timings(timings, since):
            out.append(f"| {row['finished']} | {row['build_min']} | {row['tool_commit']} |")
    out += ["", "## T4 proxy: William's minutes on QF steps per ISO week (threshold: under 60)", ""]
    if steps is None:
        out.append("Run log not readable.")
    else:
        out += [f"Source: `{run_log}`, closed START/DONE pairs for QF*/AT* ids, spore build steps excluded.", "",
                "| week | minutes | steps | unclosed starts |", "|---|---|---|---|"]
        for week, data in t4_week_minutes(steps, since, re.compile(r"^QFSPORE")).items():
            out.append(f"| {week} | {data['minutes']} | {data['steps']} | {data['unclosed']} |")
    out += ["", "## T6 review minutes", "",
            "No source records review minutes. The BASELINES.md §3 transcript method is the proxy; not computed here."]
    return "\n".join(out) + "\n"


def latest_cache(cache_dir: Path) -> Path:
    files = sorted(cache_dir.glob("gitea-pull-*.json"))
    if not files:
        raise MeasureError(f"no cache in {cache_dir}: run `pull` first, or pass --cache")
    return files[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_pull = sub.add_parser("pull", help="read-only API pull into a new cache file")
    p_pull.add_argument("--base-url", default=DEFAULT_BASE)
    p_pull.add_argument("--token-file", type=Path)
    p_pull.add_argument("--repo", action="append", help="owner/name; default: every repo with a required check")
    p_report = sub.add_parser("report", help="render the tables from a cache (no network, no token)")
    p_report.add_argument("--cache", type=Path, help="default: the newest file in --cache-dir")
    p_report.add_argument("--run-log", type=Path, default=DEFAULT_RUN_LOG)
    p_report.add_argument("--timings", type=Path, default=DEFAULT_TIMINGS)
    p_report.add_argument("--build-id", default="QFSPORE1")
    p_report.add_argument("--budget-min", type=float, default=45.0)
    for p in (p_pull, p_report):
        p.add_argument("--since", default=DEFAULT_SINCE)
        p.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    args = parser.parse_args(argv)
    try:
        since = parse_ts(args.since)
        if args.cmd == "pull":
            token, source = resolve_token(args.token_file, args.base_url)
            api = Gitea(args.base_url, token)
            cache = pull(api, since, args.repo)
            if not cache["repos"]:
                # Writing an empty cache would hide the last good one from `report`.
                first = next(iter(cache["errors"].values()), "no repo with a required check")
                raise MeasureError(f"pull got no repo ({len(cache['errors'])} errors, first: {first}); nothing written")
            path = write_cache(cache, args.cache_dir)
            print(f"wrote {path} ({api.calls} GET calls, token from {source}, "
                  f"{len(cache['repos'])} repos, {len(cache['errors'])} errors)")
            return 1 if cache["errors"] else 0
        cache_path = args.cache or latest_cache(args.cache_dir)
        try:
            cache = json.loads(cache_path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise MeasureError(f"cannot read cache {cache_path}: {exc}") from None
        if not isinstance(cache, dict) or not isinstance(cache.get("repos"), dict):
            raise MeasureError(f"cache {cache_path} has no 'repos' object")
        try:
            steps = parse_run_log(args.run_log.read_text(errors="replace").splitlines())
        except OSError:
            steps = None
        try:
            timings = json.loads(args.timings.read_text())
        except (OSError, json.JSONDecodeError):
            timings = None
        sys.stdout.write(render(cache, cache_path, since, steps, args.run_log, timings, args.timings,
                                args.build_id, args.budget_min))
        return 0
    except (MeasureError, ValueError) as exc:
        print(f"stage1_measure: {exc}", file=sys.stderr)
        return 2
    except (KeyError, TypeError, AttributeError) as exc:
        print(f"stage1_measure: malformed cache or log data ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
