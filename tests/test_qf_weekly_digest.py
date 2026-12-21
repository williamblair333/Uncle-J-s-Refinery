from contextlib import contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/qf_weekly_digest.py"
WEEK = "2026-W48"
CANARIES = ("CANARY_CMD_9f3", "CANARY_PATH_/secret/repo", "CANARY_PROMPT")
PRIVATE = " ".join(CANARIES)


@pytest.fixture
def sandbox(tmp_path):
    root = tmp_path / "repo"
    home = tmp_path / "home"
    out = tmp_path / "digest"
    (root / "scripts").mkdir(parents=True)
    (root / "state").mkdir()
    home.mkdir()
    return root, home, out


def digest_env(sandbox):
    root, _, _ = sandbox
    env = os.environ.copy()
    for key in ("QF_DIGEST_GITEA_URL", "QF_DIGEST_GITEA_TOKEN", "GIT_DIR",
                "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG"):
        env.pop(key, None)
    env.update(GIT_CEILING_DIRECTORIES=str(root.parent), GIT_CONFIG_GLOBAL=os.devnull,
               QF_ONBOARD_CONFIG=str(root / "onboard.toml"),
               GIT_CONFIG_NOSYSTEM="1", no_proxy="127.0.0.1")
    return env


def run_digest(sandbox, *args, env=None):
    root, home, out = sandbox
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), "--home", str(home),
         "--out-dir", str(out), "--week", WEEK, *args],
        capture_output=True, text=True, env=digest_env(sandbox) | (env or {}), timeout=15,
    )


def write_log(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


def stub_report(root, script, args, output):
    (root / "scripts" / script).write_text(
        f"import sys\nassert sys.argv[1:] == {args!r}\nprint({output!r})\n",
        encoding="utf-8",
    )


@pytest.fixture
def populated(sandbox):
    root, home, _ = sandbox
    (root / "state/hook-blocks.log").write_text(
        "\n".join(
            f"{day} 00:00:00 {status} {guard} {PRIVATE} session={CANARIES[0]}"
            for day, status, guard in [
                ("2026-11-16", "BLOCKED", "edit"),
                ("2026-11-22", "BLOCKED", "old"),
                ("2026-11-23", "BLOCKED", "edit"),
                ("2026-11-24", "BLOCKED", "edit"),
                ("2026-11-25", "ALLOWED", "edit"),
                ("2026-11-26", "BLOCKED", "bash"),
                ("2026-11-27", "BLOCKED", "read"),
                ("2026-11-28", "BLOCKED", "write"),
                ("2026-11-30", "BLOCKED", "edit"),
            ]
        ) + "\nbad hook line\n",
        encoding="utf-8",
    )
    now = datetime(2026, 11, 24, 12).timestamp()
    stale = datetime(2026, 11, 22, 12).timestamp()
    exclusive_end = datetime(2026, 11, 30).timestamp()
    delegate = root / "state/delegate.jsonl"
    write_log(delegate, [
        dict(ts=ts, backend=backend, ok=ok, project=PRIVATE, error=PRIVATE)
        for ts, backend, ok in [
            (now, "codex", True), (now, "codex", False), (now, "agy", True),
            (stale, "codex", True), (exclusive_end, "agy", True),
        ]
    ])
    with delegate.open("ab") as file:
        file.write(b"not JSON\n\xff\n")
    scan = home / ".claude/state/workaround-scan.jsonl"
    write_log(scan, [
        dict(ts=ts, hits=count, cwd=PRIVATE)
        for ts, count in [(now, 2), (now, 3), (stale, 100), (exclusive_end, 100), (now, -1)]
    ])
    records = home / ".local/state/quality-framework/break-glass"
    records.mkdir(parents=True)
    for name, timestamp in [("this.json", now), ("old.json", stale),
                            ("next.json", exclusive_end), ("ignored.txt", now)]:
        path = records / name
        path.write_text(json.dumps({"detail": PRIVATE}), encoding="utf-8")
        os.utime(path, (timestamp, timestamp))
    (records.parent / "break-glass-audit-seen.txt").write_text(PRIVATE, encoding="utf-8")
    (home / ".claude/projects").mkdir()
    replay = ["replay", "--days", "7"]
    stub_report(root, "workaround_seq_report.py", replay,
                f"# Report\n{PRIVATE}\n- **Events**: 4, **Flagged**: 3\n"
                "\n## Counts Per Guard\n\n| Guard | Total | Flagged |\n"
                "| --- | ---: | ---: |\n| edit | 4 | 3 |\n"
                f"\n## Flagged IDs\n- {PRIVATE}")
    stub_report(root, "sudo_handoff_report.py", replay,
                f"{PRIVATE}\nTotal hits: 4\nTotal unexcused: 2\nBy project:\n  {PRIVATE}: 4")
    stub_report(root, "meta_questions.py", ["--line", "--now", "2026-11-30"],
                "Meta-questions last week: 3 in 12 sessions (0.25/session); 4-week average 0.12 — up.")
    return sandbox


def fake_alert(sandbox, *, status="SENT", code=0):
    root, _, _ = sandbox
    calls = root / "calls.jsonl"
    alert = root / "alert"
    alert.write_text(
        f"#!{sys.executable}\nimport json, sys\n"
        f"with open({str(calls)!r}, 'a') as log:\n"
        "    log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"print({status!r})\nsys.exit({code})\n",
        encoding="utf-8",
    )
    alert.chmod(0o700)
    return calls, dict(digest_env(sandbox), QF_DIGEST_ALERT=str(alert))


def test_counts_privacy_and_atomic_output(populated):
    _, _, out = populated
    calls, env = fake_alert(populated)
    result = run_digest(populated, "--send", env=env)
    assert result.returncode == 0, result.stderr
    digest = out / f"{WEEK}.md"
    assert result.stdout.splitlines() == [str(digest), "SENT"]
    assert set(path.name for path in out.iterdir()) == {digest.name, "latest.md", ".send.lock"}
    assert digest.read_bytes() == (out / "latest.md").read_bytes()
    markdown = digest.read_text(encoding="utf-8")
    for expected in [
        f"# QF weekly digest {WEEK}",
        "| Top guards by blocks | edit 2, bash 1, read 1 |",
        "| Guard blocks (edit) | 2 this week, 1 previous week, +1 change |",
        "| Guard blocks (old) | 0 this week, 1 previous week, -1 change |",
        "| Delegate totals | 3 calls, 2 ok, 1 failed |",
        "| Delegate (agy) | 1 calls, 1 ok, 0 failed |",
        "| Delegate (codex) | 2 calls, 1 ok, 1 failed |",
        "| Gate runs | not configured (config/qf-gate-contexts.txt not found) |",
        "| Workaround scan | 2 lines, 5 hits |",
        "| Sequence flags (rolling 7 days) | 3 |",
        "| Sequence flags (edit) | 3 |",
        "| Sudo handoffs (rolling 7 days) | 4 hits, 2 unexcused |",
        "3 in 12 sessions (0.25/session); 4-week average 0.12 — up.",
        "| Break-glass records | 1 |",
        "Hook blocks parse warnings (1).",
        "Delegate parse warnings (2).",
        "Workaround scan parse warnings (1).",
    ]:
        assert expected in markdown
    [args] = [json.loads(line) for line in calls.read_text().splitlines()]
    [summary] = args
    assert len(summary.splitlines()) <= 10 and len(summary) <= 3500
    for expected in [WEEK, "edit 2, bash 1, read 1", "3 calls, 2 ok, 1 failed",
                     "Workaround hits: 5", "Sequence flags: 3", "Unexcused sudo handoffs: 2",
                     "3 in 12 sessions", str(digest)]:
        assert expected in summary
    for canary in CANARIES:
        assert canary not in markdown and canary not in summary


def test_counts_across_hook_log_rotation(sandbox):
    root, _, out = sandbox
    state = root / "state"
    (state / "hook-blocks.log.20261119").write_text(
        "2026-11-17 09:00:00 BLOCKED edit archived session=prior\n"
        "2026-11-18 09:00:00 BLOCKED bash archived session=prior\n",
        encoding="utf-8",
    )
    (state / "hook-blocks.log").write_text(
        "2026-11-23 09:00:00 BLOCKED edit current session=current\n"
        "2026-11-24 09:00:00 BLOCKED edit current session=current\n",
        encoding="utf-8",
    )
    for suffix, guard in [("bak-2026-10-16", "canary-backup"), ("pre-nul-strip", "canary-strip")]:
        (state / f"hook-blocks.log.{suffix}").write_text(
            f"2026-11-24 09:00:00 BLOCKED {guard} decoy session=decoy\n",
            encoding="utf-8",
        )

    result = run_digest(sandbox)
    assert result.returncode == 0, result.stderr
    markdown = (out / f"{WEEK}.md").read_text(encoding="utf-8")
    assert "| Top guards by blocks | edit 2 |" in markdown
    assert "| Guard blocks (edit) | 2 this week, 1 previous week, +1 change |" in markdown
    assert "| Guard blocks (bash) | 0 this week, 1 previous week, -1 change |" in markdown
    assert "canary-" not in markdown


def test_archive_parse_warnings_name_the_file(sandbox):
    root, _, out = sandbox
    state = root / "state"
    (state / "hook-blocks.log.20261022").write_text(
        "2026-05-25 11:47:13 BLOCKED grep-guard cmd=first line\nsecond line of a multi-line cmd\n",
        encoding="utf-8",
    )
    (state / "hook-blocks.log").write_text("not a hook line\n", encoding="utf-8")
    result = run_digest(sandbox)
    assert result.returncode == 0, result.stderr
    markdown = (out / f"{WEEK}.md").read_text(encoding="utf-8")
    assert "Hook blocks archive hook-blocks.log.20261022 parse warnings (2)." in markdown
    assert "- Hook blocks parse warnings (1)." in markdown


def test_missing_feeds(sandbox):
    _, _, out = sandbox
    result = run_digest(sandbox)
    assert result.returncode == 0, result.stderr
    markdown = (out / "latest.md").read_text()
    # The review and gate rows use distinct wording, so neither changes these totals.
    assert markdown.count("N/A (no data)") == 8
    assert markdown.count("missing.") == 7
    assert set(path.name for path in out.iterdir()) == {f"{WEEK}.md", "latest.md"}


def test_rejects_unsafe_meta_and_failed_replay(populated):
    root, _, out = populated
    stub_report(root, "meta_questions.py", ["--line", "--now", "2026-11-30"],
                f"Meta-questions last week: 3 in 12 sessions (0.25/session). {PRIVATE}")
    (root / "scripts/sudo_handoff_report.py").write_text(
        f"raise SystemExit({PRIVATE!r})\n", encoding="utf-8"
    )
    result = run_digest(populated)
    assert result.returncode == 0
    markdown = (out / "latest.md").read_text()
    assert "| Meta-questions | N/A (no data) |" in markdown
    assert "Meta-questions parse warnings (1)." in markdown
    assert "| Sudo handoffs (rolling 7 days) | N/A (no data) |" in markdown
    assert "Sudo replay failed." in markdown
    for canary in CANARIES:
        assert canary not in markdown + result.stdout + result.stderr


def test_send_idempotence_and_force(sandbox):
    _, home, _ = sandbox
    calls, env = fake_alert(sandbox)
    for args in [("--send",), ("--send",)]:
        assert run_digest(sandbox, *args, env=env).returncode == 0
    assert len(calls.read_text().splitlines()) == 1
    marker = home / ".local/state/quality-framework/digest-sent.txt"
    assert marker.read_text().splitlines() == [WEEK]
    assert run_digest(sandbox, "--send", "--force-send", env=env).returncode == 0
    assert len(calls.read_text().splitlines()) == 2
    assert marker.read_text().splitlines() == [WEEK, WEEK]


@pytest.mark.parametrize(("status", "code"), [("FAIL: test failure", 0), ("SENT", 1)])
def test_alert_failure_leaves_no_marker(sandbox, status, code):
    _, home, _ = sandbox
    _, env = fake_alert(sandbox, status=status, code=code)
    result = run_digest(sandbox, "--send", env=env)
    assert result.returncode == 1
    assert status in result.stdout.splitlines()
    assert not (home / ".local/state/quality-framework/digest-sent.txt").exists()


def test_print_cron(sandbox):
    root, _, out = sandbox
    result = run_digest(sandbox, "--print-cron")
    assert result.returncode == 0
    assert result.stdout == (
        f"7 6 * * 1 PATH=/usr/local/bin:/usr/bin:/bin python3 {root}/scripts/qf_weekly_digest.py "
        f">> {root}/state/qf-weekly-digest.log 2>&1 # qf-weekly-digest\n"
    )
    assert not out.exists()


def test_invalid_week(sandbox):
    result = run_digest(sandbox, "--week", "2026-W54")
    assert result.returncode == 2
    assert "invalid ISO week" in result.stderr


def test_rate_limits_last_run(sandbox):
    root, _, out = sandbox
    latest = root / "state/qf-rate-limits/latest.json"
    latest.parent.mkdir()
    latest.write_text(json.dumps({"limits": [
        {"limit": "L2", "name": "agy", "current": 94, "crossed": True},
        {"limit": "L4", "name": "guard", "current": 1, "crossed": False},
        {"limit": "L5", "name": "self-check", "current": .3, "crossed": True, "validated": False},
    ]}))
    assert run_digest(sandbox).returncode == 0
    assert ("Rate limits crossed (last run): L2 agy, L5 self-check (unvalidated classifier)"
            in (out / "latest.md").read_text())
    latest.unlink()
    assert run_digest(sandbox).returncode == 0
    assert "Rate limits crossed (last run): N/A (no data)" in (out / "latest.md").read_text()


def digest_markdown(sandbox, env=None):
    result = run_digest(sandbox, env=env)
    assert result.returncode == 0, result.stderr
    return (sandbox[2] / "latest.md").read_text(encoding="utf-8")


REVIEW_EXEC = "exec python3 -I -B in/.quality/review/review.py --gate"


def configure_review_repos(sandbox, repos):
    config = sandbox[0] / "config"
    config.mkdir(exist_ok=True)
    (config / "qf-review-repos.txt").write_text(
        "# Review repositories\n"
        + "".join(f"{repo}\tfrom={from_date}\n" for repo, from_date in repos.items()),
        encoding="utf-8",
    )


def gitea_ts(day):
    return datetime(2026, 11, day, 12).astimezone().isoformat()


def review_status(context, day, job_id, *, repo="o/r", state="success"):
    return {
        "context": context,
        "status": state,
        "created_at": gitea_ts(day),
        "target_url": f"https://gitea.example/{repo}/actions/runs/1/jobs/{job_id}",
    }


def job_step(script_lines, output_lines):
    ts = "2026-11-26T12:00:00.0000000Z "
    lines = ["::group::Run set -eu", *script_lines, "::endgroup::", *output_lines]
    return "".join(f"{ts}{line}\n" for line in lines)


@contextmanager
def gitea_server(routes):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            path = self.path.partition("?")[0]
            requests.append(path)
            if self.headers.get("Authorization") != "token T":
                self.send_error(401)
            elif path not in routes:
                self.send_error(404)
            else:
                body = routes[path]
                if callable(body):
                    body = body(self.path)
                elif isinstance(body, list):
                    query = parse_qs(urlsplit(self.path).query)
                    if "page" in query:
                        page = int(query["page"][0])
                        limit = int(query.get("limit", ["50"])[0])
                        body = body[(page - 1) * limit : page * limit]
                if isinstance(body, int):
                    self.send_error(body)
                elif isinstance(body, (bytes, str)):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(body.encode("utf-8") if isinstance(body, str) else body)
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(body).encode("utf-8"))

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield {"QF_DIGEST_GITEA_URL": f"http://127.0.0.1:{server.server_port}",
                   "QF_DIGEST_GITEA_TOKEN": "T"}, requests
        finally:
            server.shutdown()
            thread.join()


def test_review_calls_counted_and_deduped(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    routes = {
        "/api/v1/repos/o/r/pulls": [
            {"head": {"sha": "abc"}, "updated_at": gitea_ts(26)},
            {"head": {"sha": "def"}, "updated_at": gitea_ts(27)},
        ],
        "/api/v1/repos/o/r/commits/abc/statuses": [
            review_status("QF review / design", 26, 11),
            review_status("QF review / adversarial", 26, 11),
        ],
        "/api/v1/repos/o/r/commits/def/statuses": [
            review_status("QF review / adversarial", 27, 12),
        ],
        "/api/v1/repos/o/r/actions/jobs/11/logs": job_step(
            [REVIEW_EXEC],
            [
                "QF-COUNT v1 gate=design reviewer=local",
                "QF-COUNT v1 gate=design reviewer=local",
                "QF-COUNT v1 gate=adversarial reviewer=cloud",
            ],
        ),
        "/api/v1/repos/o/r/actions/jobs/12/logs": job_step(
            [REVIEW_EXEC],
            ["QF-COUNT v1 gate=adversarial reviewer=local"],
        ),
    }
    with gitea_server(routes) as (env, requests):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | 3 local, 1 cloud (counts from 2026-11-01; 40/week cloud cap) |" in markdown
    assert requests.count("/api/v1/repos/o/r/actions/jobs/11/logs") == 1


def test_review_calls_ignores_non_review_step_and_near_misses(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    log = (
        job_step(["echo setup"], ["QF-COUNT v1 gate=design reviewer=local"])
        + job_step(
            [REVIEW_EXEC],
            [
                "QF-COUNT v1 gate=design reviewer=local",
                "QF-COUNT v1 gate=design reviewer=local extra",
                "QF-COUNT v2 gate=design reviewer=local",
                "QF-COUNT v1 gate=x reviewer=local",
                "QF-COUNT v1  gate=design reviewer=local",
            ],
        )
    )
    routes = {
        "/api/v1/repos/o/r/pulls": [{"head": {"sha": "abc"}, "updated_at": gitea_ts(26)}],
        "/api/v1/repos/o/r/commits/abc/statuses": [review_status("QF review / design", 26, 21)],
        "/api/v1/repos/o/r/actions/jobs/21/logs": log,
    }
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | 1 local, 0 cloud (counts from 2026-11-01; 40/week cloud cap) |" in markdown


def test_review_calls_skips_statuses_outside_week_or_before_from_date(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-26"})
    routes = {
        "/api/v1/repos/o/r/pulls": [{"head": {"sha": "abc"}, "updated_at": gitea_ts(27)}],
        "/api/v1/repos/o/r/commits/abc/statuses": [
            review_status("QF review / early-week", 22, 31),
            review_status("QF review / before-from", 25, 32),
            review_status("QF review / late-week", 30, 33),
            review_status("QF review / valid", 26, 34),
        ],
        "/api/v1/repos/o/r/actions/jobs/34/logs": job_step(
            [REVIEW_EXEC],
            ["QF-COUNT v1 gate=design reviewer=local"],
        ),
    }
    with gitea_server(routes) as (env, requests):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | 1 local, 0 cloud (counts from 2026-11-26; 40/week cloud cap) |" in markdown
    for skipped_id in (31, 32, 33):
        assert f"/api/v1/repos/o/r/actions/jobs/{skipped_id}/logs" not in requests


def test_review_calls_from_date_after_week(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-12-01"})
    with gitea_server({}) as (env, requests):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | counts not started |" in markdown
    assert requests == []


def test_review_calls_log_http_500(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    routes = {
        "/api/v1/repos/o/r/pulls": [{"head": {"sha": "abc"}, "updated_at": gitea_ts(26)}],
        "/api/v1/repos/o/r/commits/abc/statuses": [review_status("QF review / design", 26, 41)],
        "/api/v1/repos/o/r/actions/jobs/41/logs": 500,
    }
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | counts unavailable |" in markdown
    assert "Stage 2 review calls (o/r): Gitea API failed" in markdown


def test_review_calls_log_over_4_mib(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    oversized = b"2026-11-26T12:00:00.0000000Z " + b"x" * (4 * 1024 * 1024 + 1)
    routes = {
        "/api/v1/repos/o/r/pulls": [{"head": {"sha": "abc"}, "updated_at": gitea_ts(26)}],
        "/api/v1/repos/o/r/commits/abc/statuses": [review_status("QF review / design", 26, 51)],
        "/api/v1/repos/o/r/actions/jobs/51/logs": oversized,
    }
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | counts unavailable |" in markdown
    assert "log over 4 MiB" in markdown


def test_review_calls_over_200_jobs(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    statuses = [review_status("QF review / design", 26, jid) for jid in range(1, 202)]
    routes = {
        "/api/v1/repos/o/r/pulls": [{"head": {"sha": "abc"}, "updated_at": gitea_ts(26)}],
        "/api/v1/repos/o/r/commits/abc/statuses": statuses,
    }
    for jid in range(1, 202):
        routes[f"/api/v1/repos/o/r/actions/jobs/{jid}/logs"] = job_step([REVIEW_EXEC], [])
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | counts unavailable (over 200 jobs) |" in markdown


def test_review_calls_missing_review_step_keeps_other_counts(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    routes = {
        "/api/v1/repos/o/r/pulls": [{"head": {"sha": "abc"}, "updated_at": gitea_ts(26)}],
        "/api/v1/repos/o/r/commits/abc/statuses": [
            review_status("QF review / design", 26, 61),
            review_status("QF review / adversarial", 26, 62),
        ],
        "/api/v1/repos/o/r/actions/jobs/61/logs": job_step(
            [REVIEW_EXEC],
            ["QF-COUNT v1 gate=design reviewer=local"],
        ),
        "/api/v1/repos/o/r/actions/jobs/62/logs": job_step(["echo no review"], ["done"]),
    }
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | 1 local, 0 cloud (counts from 2026-11-01; 40/week cloud cap) |" in markdown
    assert "review step not found in job" in markdown


def test_review_calls_not_configured(sandbox):
    markdown = digest_markdown(sandbox)
    assert "| Stage 2 review calls | not configured (config/qf-review-repos.txt not found) |" in markdown


def test_review_calls_never_shows_zero_local_on_repo_error(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01", "o/broken": "2026-11-01"})
    routes = {
        "/api/v1/repos/o/r/pulls": [],
        "/api/v1/repos/o/broken/pulls": 500,
    }
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | 0 local" not in markdown
    assert "| Stage 2 review calls | counts unavailable |" in markdown


TASKS = "/api/v1/repos/o/r/actions/tasks"


def failed_task(number, sha, day=26, event="pull_request"):
    return dict(event=event, status="failure", head_branch=f"#{number}",
                head_sha=sha, created_at=gitea_ts(day))


def task_page(*tasks):
    return dict(workflow_runs=list(tasks), total_count=len(tasks))


def configure_gates(sandbox, *repos):
    config = sandbox[0] / "config"
    config.mkdir(exist_ok=True)
    (config / "qf-gate-contexts.txt").write_text(
        "# Gated repositories\n" + "".join(f"{repo}\tgate/*\n" for repo in repos),
        encoding="utf-8",
    )


@pytest.fixture
def gitea():
    def timestamp(day):
        return datetime(2026, 11, day, 12).astimezone().isoformat()

    def status(context, state, day):
        return dict(context=context, status=state, created_at=timestamp(day))

    routes = {
        TASKS: task_page(failed_task(1, "a" * 40), failed_task(2, "b" * 40)),
        "/api/v1/repos/o/r/pulls": [
            dict(number=1, head={"sha": "a" * 40}, updated_at=timestamp(27)),
            dict(number=2, head={"sha": "b" * 40}, updated_at=timestamp(26)),
            dict(head={"sha": "old"}, updated_at=timestamp(22)),
        ],
        f"/api/v1/repos/o/r/commits/{'a' * 40}/statuses": [
            status("gate/build", "success", 26),
            status("gate/build", "failure", 25),
            status("gate/build", "failure", 24),
            status("gate/build", "pending", 24),
            status("other/build", "failure", 25),
            status("gate/early", "failure", 22),
            status("gate/late", "failure", 30),
        ],
        f"/api/v1/repos/o/r/commits/{'b' * 40}/statuses": [
            status("gate/build", "failure", 25),
        ],
    }
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.partition("?")[0]
            requests.append(path)
            if self.headers.get("Authorization") != "token T":
                self.send_error(401)
            elif path == "/api/v1/repos/o/broken/pulls":
                self.send_error(500)
            elif path not in routes:
                self.send_error(404)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(routes[path]).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield {"QF_DIGEST_GITEA_URL": f"http://127.0.0.1:{server.server_port}",
                   "QF_DIGEST_GITEA_TOKEN": "T"}, requests
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("case", ["replaced", "cap", "malformed", "read_error"])
def test_gate_task_history(sandbox, monkeypatch, case):
    configure_gates(sandbox, "o/r")
    monkeypatch.setenv("QF_DIGEST_GITEA_URL", "http://127.0.0.1")
    monkeypatch.setenv("QF_DIGEST_GITEA_TOKEN", "T")
    gate_runs = runpy.run_path(str(SCRIPT))["gate_runs"]
    old, new, other = ("a" * 40, "b" * 40, "c" * 40)
    paths = []

    def get(base, token, path):
        paths.append(path)
        if "/pulls?" in path:
            return [dict(number=61, head={"sha": new}, updated_at=gitea_ts(27))]
        if "/actions/tasks?" in path:
            if path.endswith("&page=1"):
                tasks = [failed_task(62, other), failed_task(63, "d" * 40, event="push")]
                tasks.extend([failed_task(61, old, 22)] * 48)
                return dict(workflow_runs=tasks, total_count=150)
            if case == "malformed":
                return dict(workflow_runs={}, total_count=150)
            if case == "read_error":
                raise OSError
            return dict(workflow_runs=[failed_task(61, old, 21)] * 50, total_count=150)
        context, state = {new: ("gate/build", "success"), old: ("gate/build", "failure"),
                          other: ("lint", "failure")}[path.split("/")[-2]]
        return [dict(context=context, status=state, created_at=gitea_ts(23))]

    monkeypatch.setitem(gate_runs.__globals__, "gitea_get", get)
    monkeypatch.setitem(gate_runs.__globals__, "MAX_GITEA_PAGES", 1 if case == "cap" else 3)
    notes = []
    rows = gate_runs(sandbox[0], datetime(2026, 11, 23).timestamp(), datetime(2026, 11, 30).timestamp(), notes)
    if case == "replaced":
        assert rows == [
            ("Gate runs (o/r)", "1 runs: 1 success"),
            ("Gate failures (o/r)", "1 failed heads: 0 real, 0 false (0 PRs), 0 test, 1 UNCLASSIFIED"),
        ]
        assert notes == ["Unclassified gate failure: o/r#61 aaaaaaaaaaaa (gate/build)"]
        assert len(paths) == 6
        assert all("d" * 40 not in path for path in paths)
    else:
        assert rows == [("Gate runs (o/r)", "N/A (no data)")]
        assert "Gitea API failed" in notes[0]
    assert [p for p in paths if "/actions/tasks?" in p] == [
        f"/repos/o/r/actions/tasks?limit=50&page={n}" for n in range(1, 2 if case == "cap" else 3)
    ]


def test_shared_gate_head_read_once(sandbox, monkeypatch):
    configure_gates(sandbox, "o/r")
    root = sandbox[0]
    (root / "state/qf-gate-failures.tsv").write_text("bad\no/r\taaaaaaaaaaaa\tfalse\tprivate\n")
    monkeypatch.setenv("QF_DIGEST_GITEA_URL", "http://127.0.0.1")
    monkeypatch.setenv("QF_DIGEST_GITEA_TOKEN", "T")
    gate_runs = runpy.run_path(str(SCRIPT))["gate_runs"]
    responses = iter([
        [dict(number=n, head={"sha": "a" * 40}, updated_at=gitea_ts(26)) for n in (1, 2)],
        task_page(*(failed_task(n, "a" * 40) for n in (1, 2))),
        [dict(context="gate/build", status=s, created_at=gitea_ts(d))
         for s, d in [("success", 27), ("failure", 26), ("error", 25)]],
    ])
    monkeypatch.setitem(gate_runs.__globals__, "gitea_get", lambda *args: next(responses))
    notes = []
    rows = gate_runs(root, datetime(2026, 11, 23).timestamp(), datetime(2026, 11, 30).timestamp(), notes)
    assert rows == [
        ("Gate runs (o/r)", "1 runs: 1 success"),
        ("Gate failures (o/r)", "2 failed heads: 0 real, 2 false (2 PRs), 0 test, 0 UNCLASSIFIED"),
    ]
    assert notes == ["Invalid gate classification on line 1."]


def test_gate_failure_classes(sandbox):
    configure_gates(sandbox, "o/r")
    pulls = []
    routes = {"/api/v1/repos/o/r/pulls": pulls}
    lines = ["# classifications", "", "private", "o/r\tffffffffffff\tunknown\tprivate"]
    for digit, number, kind in [("a", 1, "false"), ("b", 1, "false"), ("c", 2, "real"), ("d", 3, "test")]:
        sha = digit * 40
        pulls.append(dict(number=number, head={"sha": sha}, updated_at=gitea_ts(26), title="private"))
        routes[f"/api/v1/repos/o/r/commits/{sha}/statuses"] = [
            dict(context="gate/build", status="error", created_at=gitea_ts(25), description="private")
        ]
        lines.append(f"o/r\t{sha[:12]}\t{kind}\tprivate")
    routes[TASKS] = task_page(*(failed_task(p["number"], p["head"]["sha"]) for p in pulls))
    (sandbox[0] / "state/qf-gate-failures.tsv").write_text("\n".join(lines))
    with gitea_server(routes) as (env, requests):
        markdown = digest_markdown(sandbox, env)
    assert len(requests) == len(routes)
    assert "| Gate failures (o/r) | 4 failed heads: 1 real, 2 false (1 PRs), 1 test, 0 UNCLASSIFIED |" in markdown
    assert "line 3." in markdown and "line 4." in markdown
    assert "private" not in markdown and "unknown" not in markdown


@pytest.mark.parametrize("partial", [False, True])
def test_unclassified_gate_failures(sandbox, partial):
    configure_gates(sandbox, "o/r")
    sha = "a" * 40
    pulls = [dict(number=7, head={"sha": sha}, updated_at=gitea_ts(26))]
    if partial:
        pulls.append(dict(number=8, head={"sha": "b" * 40}, updated_at=gitea_ts(26)))
    routes = {
        TASKS: task_page(failed_task(7, sha)),
        "/api/v1/repos/o/r/pulls": pulls,
        f"/api/v1/repos/o/r/commits/{sha}/statuses": [
            dict(context=f"gate/{i:02}", status="failure", created_at=gitea_ts(25)) for i in range(22)
        ],
    }
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    if partial:
        assert "| Gate runs (o/r) | N/A (no data) |" in markdown
        assert "Gate failures (o/r)" not in markdown and "Unclassified gate failure:" not in markdown
    else:
        assert "22 UNCLASSIFIED" in markdown
        assert markdown.count("Unclassified gate failure:") == 20
        assert "Unclassified gate failure: o/r#7 aaaaaaaaaaaa (gate/00)" in markdown
        assert "and 2 more" in markdown


@pytest.mark.parametrize("broken", [False, True])
def test_gate_runs(sandbox, gitea, broken):
    env, requests = gitea
    repos = ["o/r"]
    if broken:
        repos.append("o/broken")
    configure_gates(sandbox, *repos)
    markdown = digest_markdown(sandbox, env)
    assert "| Gate runs (o/r) | 2 runs: 1 success, 1 failure |" in markdown
    assert "| Gate failures (o/r) | 2 failed heads: 0 real, 0 false (0 PRs), 0 test, 2 UNCLASSIFIED |" in markdown
    assert "Unclassified gate failure: o/r#1 aaaaaaaaaaaa (gate/build)" in markdown
    assert "/api/v1/repos/o/r/commits/old/statuses" not in requests
    if broken:
        assert "/api/v1/repos/o/broken/pulls" in requests
        assert "| Gate runs (o/broken) | N/A (no data) |" in markdown
        assert "Gate runs (o/broken): Gitea API failed (HTTPError)." in markdown
    else:
        assert "Gitea API failed" not in markdown


@pytest.mark.parametrize("contents", ["T\n", "", None])
def test_gitea_settings_with_drift_token(sandbox, monkeypatch, contents):
    root, _, _ = sandbox
    monkeypatch.delenv("QF_DIGEST_GITEA_URL", raising=False)
    monkeypatch.delenv("QF_DIGEST_GITEA_TOKEN", raising=False)
    monkeypatch.setenv("QF_ONBOARD_CONFIG", str(root / "onboard.toml"))
    token = root / "token"
    if contents is not None:
        token.write_text(contents)
    (root / "onboard.toml").write_text(f'drift_token = "{token}"')

    def git(args, **kwargs):
        assert args == ["git", "-C", str(root), "config", "--get", "remote.origin.url"]
        return subprocess.CompletedProcess(args, 0, stdout="https://example.test/o/r\n")

    monkeypatch.setattr(subprocess, "run", git)
    settings = runpy.run_path(str(SCRIPT))["gitea_settings"](root)
    assert settings == (("https://example.test", "T") if contents else None)


def test_gate_runs_without_settings(sandbox):
    configure_gates(sandbox, "o/r")
    markdown = digest_markdown(sandbox)
    assert "| Gate runs | N/A (no data) |" in markdown
    assert "Gate runs: no Gitea URL or token." in markdown


def paged_route(pages, seen=None):
    def handler(raw_path):
        query = parse_qs(urlsplit(raw_path).query)
        page = int(query.get("page", ["1"])[0])
        if seen is not None:
            seen.append(page)
        return pages(page) if callable(pages) else pages.get(page, [])
    return handler


def test_pulls_pagination_across_two_pages_review_and_gate(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    configure_gates(sandbox, "o/r")
    prs_p1 = [{"head": {"sha": f"sha{i:02d}"}, "updated_at": gitea_ts(26)} for i in range(50)]
    prs_p2 = [{"head": {"sha": "sha50"}, "updated_at": gitea_ts(26)}]
    routes = {
        TASKS: task_page(),
        "/api/v1/repos/o/r/pulls": paged_route({1: prs_p1, 2: prs_p2}),
        "/api/v1/repos/o/r/commits/sha50/statuses": [
            review_status("QF review / design", 26, 501),
            {"context": "gate/build", "status": "success", "created_at": gitea_ts(26)},
        ],
        "/api/v1/repos/o/r/actions/jobs/501/logs": job_step(
            [REVIEW_EXEC],
            ["QF-COUNT v1 gate=design reviewer=local"],
        ),
    }
    for i in range(50):
        routes[f"/api/v1/repos/o/r/commits/sha{i:02d}/statuses"] = [
            {"context": "gate/build", "status": "success", "created_at": gitea_ts(26)},
        ]
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | 1 local, 0 cloud (counts from 2026-11-01; 40/week cloud cap) |" in markdown
    assert "| Gate runs (o/r) | 51 runs: 51 success |" in markdown


def test_statuses_pagination_across_two_pages(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    configure_gates(sandbox, "o/r")
    statuses_p1 = [
        {"context": f"other/check-{i}", "status": "success", "created_at": gitea_ts(26)}
        for i in range(50)
    ]
    statuses_p2 = [
        review_status("QF review / design", 26, 601),
        {"context": "gate/build", "status": "failure", "created_at": gitea_ts(26)},
    ] + [
        {"context": f"other/check-{i}", "status": "success", "created_at": gitea_ts(26)}
        for i in range(50, 58)
    ]
    routes = {
        TASKS: task_page(failed_task(1, "a" * 40)),
        "/api/v1/repos/o/r/pulls": [{"number": 1, "head": {"sha": "a" * 40}, "updated_at": gitea_ts(26)}],
        f"/api/v1/repos/o/r/commits/{'a' * 40}/statuses": paged_route({1: statuses_p1, 2: statuses_p2}),
        "/api/v1/repos/o/r/actions/jobs/601/logs": job_step(
            [REVIEW_EXEC],
            ["QF-COUNT v1 gate=design reviewer=cloud"],
        ),
    }
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | 0 local, 1 cloud (counts from 2026-11-01; 40/week cloud cap) |" in markdown
    assert "| Gate runs (o/r) | 1 runs: 1 failure |" in markdown


def test_pulls_pagination_stops_when_last_pr_older_than_window(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    configure_gates(sandbox, "o/r")
    seen_pages = []
    prs_p1 = [{"head": {"sha": f"sha{i:02d}"}, "updated_at": gitea_ts(26)} for i in range(50)]
    prs_p2 = [{"head": {"sha": f"old{i:02d}"}, "updated_at": gitea_ts(22)} for i in range(50)]
    prs_p3 = [{"head": {"sha": "never"}, "updated_at": gitea_ts(20)}]
    routes = {
        TASKS: task_page(),
        "/api/v1/repos/o/r/pulls": paged_route({1: prs_p1, 2: prs_p2, 3: prs_p3}, seen=seen_pages),
    }
    for i in range(50):
        routes[f"/api/v1/repos/o/r/commits/sha{i:02d}/statuses"] = []
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | 0 local, 0 cloud (counts from 2026-11-01; 40/week cloud cap) |" in markdown
    assert "| Gate runs (o/r) | 0 runs |" in markdown
    # Both review_calls and gate_runs fetch pulls and each should stop at page 2 without requesting page 3.
    assert seen_pages == [1, 2, 1, 2]
    assert 3 not in seen_pages


def test_pulls_pagination_cap_reports_counts_unavailable(sandbox):
    configure_review_repos(sandbox, {"o/r": "2026-11-01"})
    full_page = [{"head": {"sha": "abc"}, "updated_at": gitea_ts(26)} for _ in range(50)]
    routes = {
        "/api/v1/repos/o/r/pulls": paged_route(lambda _page: full_page),
        "/api/v1/repos/o/r/commits/abc/statuses": [],
    }
    with gitea_server(routes) as (env, _):
        markdown = digest_markdown(sandbox, env)
    assert "| Stage 2 review calls | counts unavailable |" in markdown
    assert "Stage 2 review calls (o/r): Gitea API failed" in markdown
