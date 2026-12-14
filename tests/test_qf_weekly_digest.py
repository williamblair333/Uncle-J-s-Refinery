from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread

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
    env.update(QF_REVIEW_COUNTS=str(root / "state/review-counts.json"),
               GIT_CEILING_DIRECTORIES=str(root.parent), GIT_CONFIG_GLOBAL=os.devnull,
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
        "| Stage 2 review calls | feed not installed |",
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
    assert "| Stage 2 review calls | feed not installed |" in markdown
    assert "Review ledger feed not installed (the counts summarizer needs the QF sudo step)." in markdown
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


def review_day(local, cloud):
    return {"design": {"local": local, "cloud": cloud},
            "adversarial": {"local": 2, "cloud": 1}}


def write_counts(sandbox, **changes):
    data = dict(schema=1, generated=int(datetime.now().timestamp()), days_covered=35,
                unreadable_lines=0, days={"2026-11-24": review_day(1, 2)})
    data.update(changes)
    Path(digest_env(sandbox)["QF_REVIEW_COUNTS"]).write_text(json.dumps(data), encoding="ascii")


def test_review_calls_week_boundaries(sandbox):
    write_counts(sandbox, days={
        "2026-11-22": review_day(100, 100),
        "2026-11-23": review_day(1, 2),
        "2026-11-29": review_day(3, 5),
        "2026-11-30": review_day(100, 100),
    })
    markdown = digest_markdown(sandbox)
    assert "| Stage 2 review calls | 8 local, 9 cloud (40/week cloud cap) |" in markdown
    assert "over 2 days old" not in markdown


@pytest.mark.parametrize("problem", ["corrupt", "schema", "negative"])
def test_review_calls_unreadable(sandbox, problem):
    if problem == "corrupt":
        Path(digest_env(sandbox)["QF_REVIEW_COUNTS"]).write_text("{", encoding="ascii")
    elif problem == "schema":
        write_counts(sandbox, schema=2)
    else:
        write_counts(sandbox, days={"2026-11-24": review_day(-1, 2)})
    markdown = digest_markdown(sandbox)
    assert "| Stage 2 review calls | N/A (no data) |" in markdown
    assert "Review ledger counts file unreadable." in markdown


@pytest.mark.parametrize(("changes", "note"), [
    ({"generated": 946684800}, "Review ledger counts are over 2 days old"),
    ({"unreadable_lines": 3}, "Review ledger has 3 unreadable line(s)."),
])
def test_review_calls_warnings_preserve_counts(sandbox, changes, note):
    write_counts(sandbox, **changes)
    markdown = digest_markdown(sandbox)
    assert "| Stage 2 review calls | 3 local, 3 cloud (40/week cloud cap) |" in markdown
    assert note in markdown


def configure_gates(sandbox, *repos):
    config = sandbox[0] / "config"
    config.mkdir()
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
        "/api/v1/repos/o/r/pulls": [
            dict(head={"sha": "abc"}, updated_at=timestamp(27)),
            dict(head={"sha": "def"}, updated_at=timestamp(26)),
            dict(head={"sha": "old"}, updated_at=timestamp(22)),
        ],
        "/api/v1/repos/o/r/commits/abc/statuses": [
            status("gate/build", "success", 26),
            status("gate/build", "pending", 24),
            status("other/build", "failure", 25),
            status("gate/early", "failure", 22),
            status("gate/late", "failure", 30),
        ],
        "/api/v1/repos/o/r/commits/def/statuses": [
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


@pytest.mark.parametrize("broken", [False, True])
def test_gate_runs(sandbox, gitea, broken):
    env, requests = gitea
    repos = ["o/r"]
    if broken:
        repos.append("o/broken")
    configure_gates(sandbox, *repos)
    markdown = digest_markdown(sandbox, env)
    assert "| Gate runs (o/r) | 2 runs: 1 success, 1 failure |" in markdown
    assert "/api/v1/repos/o/r/commits/old/statuses" not in requests
    if broken:
        assert "/api/v1/repos/o/broken/pulls" in requests
        assert "| Gate runs (o/broken) | N/A (no data) |" in markdown
        assert "Gate runs (o/broken): Gitea API failed (HTTPError)." in markdown
    else:
        assert "Gitea API failed" not in markdown


def test_gate_runs_without_settings(sandbox):
    configure_gates(sandbox, "o/r")
    markdown = digest_markdown(sandbox)
    assert "| Gate runs | N/A (no data) |" in markdown
    assert "Gate runs: no Gitea URL or token (git credential fill gave none)." in markdown
