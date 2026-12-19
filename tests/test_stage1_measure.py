"""scripts/quality-framework/stage1_measure.py: parsing and arithmetic of the Stage 1 measurements, offline.

No test touches the network: the Gitea client is replaced by a dict of canned pages, and `git credential fill`
by a stub, so the token paths and the "token never printed" rule are checked without a real token.
"""
import importlib.util
import json
import os
import pathlib
import re
import stat
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "quality-framework" / "stage1_measure.py"
spec = importlib.util.spec_from_file_location("stage1_measure", SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

SINCE = m.parse_ts("2026-12-07T16:27:26Z")
EST = timezone(timedelta(hours=-5))


def st(context, status, ts):
    return {"context": context, "status": status, "created_at": ts, "updated_at": ts, "target_url": ""}


def pr(number, statuses, created="2026-12-18T17:09:18Z", merged="2026-12-18T17:34:47Z"):
    return {"number": number, "title": "t", "created_at": created, "merged_at": merged, "head_sha": "a" * 40,
            "statuses": statuses}


GATE = "QF gate B / floor (pull_request)"
CI = "ci / check (pull_request)"


# ---------- contexts ----------

@pytest.mark.parametrize("context,expected", [
    (GATE, True),
    ("QF review / design (pull_request)", True),
    ("qf-canary/qf-a2-canary-gates: QF gate / floor (pull_request)", True),
    (CI, False),
    ("CI / pytest (full suite) (pull_request)", False),
    ("break-glass", False),
])
def test_is_gate_context(context, expected):
    assert m.is_gate_context(context) is expected


# ---------- final_run ----------

def test_final_run_single_cycle():
    run = m.final_run([st(GATE, "pending", "2026-12-18T17:09:19Z"), st(GATE, "pending", "2026-12-18T17:09:21Z"),
                       st(GATE, "success", "2026-12-18T17:10:02Z")])
    assert run["start"] == m.parse_ts("2026-12-18T17:09:19Z")
    assert run["end"] == m.parse_ts("2026-12-18T17:10:02Z")
    assert (run["state"], run["reruns"]) == ("success", 0)


def test_final_run_takes_the_last_cycle_after_a_rerun():
    run = m.final_run([st(GATE, "failure", "2026-12-18T10:05:00Z"), st(GATE, "pending", "2026-12-18T10:00:00Z"),
                       st(GATE, "pending", "2026-12-18T11:00:00Z"), st(GATE, "success", "2026-12-18T11:02:00Z")])
    assert run["start"] == m.parse_ts("2026-12-18T11:00:00Z")
    assert run["reruns"] == 1


def test_final_run_never_finished_is_none():
    assert m.final_run([st(GATE, "pending", "2026-12-18T10:00:00Z")]) is None


# ---------- pr_wait (T3 definition) ----------

def test_gate_finishing_before_ci_adds_no_wait():
    """Real spore #77: gate done 17:10:02, ci done 17:10:19 -> added wait 0, gate time 0.72 min."""
    row = m.pr_wait(pr(77, [st(CI, "success", "2026-12-18T17:10:19Z"), st(GATE, "success", "2026-12-18T17:10:02Z"),
                            st(CI, "pending", "2026-12-18T17:09:22Z"), st(GATE, "pending", "2026-12-18T17:09:21Z"),
                            st(GATE, "pending", "2026-12-18T17:09:19Z"), st(CI, "pending", "2026-12-18T17:09:19Z")]))
    assert row["status"] == "measured"
    assert row["added_wait_min"] == 0.0
    assert row["gate_time_min"] == pytest.approx(43 / 60, abs=0.01)
    assert row["open_to_merge_min"] == pytest.approx(25.48, abs=0.01)


def test_gate_finishing_after_ci_adds_the_difference():
    row = m.pr_wait(pr(1, [st(GATE, "pending", "2026-12-18T10:00:00Z"), st(CI, "pending", "2026-12-18T10:00:00Z"),
                           st(CI, "success", "2026-12-18T10:02:00Z"), st(GATE, "success", "2026-12-18T10:05:00Z")]))
    assert row["added_wait_min"] == 3.0
    assert row["gate_time_min"] == 5.0


def test_no_plain_ci_counts_the_whole_gate():
    row = m.pr_wait(pr(2, [st("QF figure / figure (pull_request)", "pending", "2026-12-18T10:00:00Z"),
                           st("QF figure / figure (pull_request)", "success", "2026-12-18T10:00:30Z"),
                           st("QF recheck / recheck (pull_request)", "pending", "2026-12-18T10:00:00Z"),
                           st("QF recheck / recheck (pull_request)", "success", "2026-12-18T10:01:00Z")]))
    assert row["has_plain_ci"] is False
    assert row["added_wait_min"] == row["gate_time_min"] == 1.0


def test_ci_done_before_a_gate_rerun_counts_from_the_rerun_start():
    row = m.pr_wait(pr(3, [st(CI, "success", "2026-12-18T10:02:00Z"),
                           st(GATE, "pending", "2026-12-18T10:00:00Z"), st(GATE, "failure", "2026-12-18T10:03:00Z"),
                           st(GATE, "pending", "2026-12-18T12:00:00Z"), st(GATE, "success", "2026-12-18T12:04:00Z")]))
    assert row["added_wait_min"] == 4.0
    assert row["reruns"] == 1


def test_break_glass_marker_is_not_a_gate_and_no_gate_is_reported():
    row = m.pr_wait(pr(4, [st("break-glass", "success", "2026-12-18T10:00:00Z"), st(CI, "success", "2026-12-18T10:01:00Z")]))
    assert row["status"] == "no_gate_status"
    assert row["break_glass"] is True


def test_t3_rows_only_repos_requiring_a_qf_context_and_window():
    cache = {"repos": {
        "bill/spore": {"required_contexts": [GATE], "merged_prs": [
            pr(1, [st(GATE, "pending", "2026-12-18T10:00:00Z"), st(GATE, "success", "2026-12-18T10:01:00Z")]),
            pr(2, [], created="2026-12-01T00:00:00Z", merged="2026-12-02T00:00:00Z")]},
        "bill/Uncle-J-s-Refinery": {"required_contexts": [], "merged_prs": [pr(9, [])]},
    }}
    out = m.t3_rows(cache, SINCE)
    assert list(out) == ["bill/spore"]
    assert out["bill/spore"]["added_wait"]["count"] == 1
    assert [r["number"] for r in out["bill/spore"]["rows"]] == [1]


# ---------- stats ----------

def test_percentile_nearest_rank_and_median():
    values = [float(v) for v in range(1, 11)]
    assert m.percentile(values, 90) == 9.0
    assert m.percentile([5.0], 90) == 5.0
    assert m.percentile([], 90) is None
    assert m.median([3.0, 1.0, 2.0]) == 2.0
    assert m.median([1.0, 2.0, 3.0, 4.0]) == 2.5
    assert m.summarize([1.0, 12.0])["over_10"] == 1


# ---------- run log (T5, T4) ----------

RUN_LOG = """\
=== START QFSPORE1 2026-12-16 16:31:17
=== STEP build (about 25 min) 2026-12-16 16:31:17
=== DONE QFSPORE1 rc=10 (build failed rc=1) 2026-12-16 16:31:39
=== START QFSPORE1 2026-12-16 17:30:00
Image built in 41 min.
=== DONE QFSPORE1 rc=10 (spore.raw was not rebuilt) 2026-12-16 18:11:07
=== START QFSPORE1B 2026-12-16 18:12:29
=== START QFMC 2026-12-19T09:41:31
=== DONE QFMC rc=0 (ok) 2026-12-19T09:42:05
=== START AT5 2026-12-17 07:04:24
   DONE revoke id 50 (204)
=== DONE NOSTART rc=0 2026-12-17 08:00:00
"""


def test_parse_run_log_pairs_formats_and_image_line():
    steps = m.parse_run_log(RUN_LOG.splitlines(), EST)
    ids = [(s["id"], s["end"] is not None) for s in steps]
    assert ids == [("QFSPORE1", True), ("QFSPORE1", True), ("QFSPORE1B", False), ("QFMC", True), ("AT5", False)]
    assert steps[0]["start"] == datetime(2026, 12, 16, 21, 31, 17, tzinfo=timezone.utc)
    assert steps[1]["image_built_min"] == 41.0
    assert steps[0]["image_built_min"] is None
    assert steps[3]["rc"] == 0


def test_parse_run_log_offset_timestamps_win_over_the_default_zone():
    """Since 12-19 the run log writes `=== START QFX3 2026-12-19T12:10:26-05:00 ` (offset, trailing space)."""
    lines = ["=== START QFX3 2026-12-19T12:10:26-05:00 ", "=== DONE QFX3 rc=0 (ok) 2026-12-19T12:18:15-05:00"]
    (step,) = m.parse_run_log(lines, timezone.utc)
    assert step["start"] == datetime(2026, 12, 19, 17, 10, 26, tzinfo=timezone.utc)
    assert step["rc"] == 0 and step["result"] == "rc=0 (ok)"


def test_t5_attempts_judge_on_image_time_else_span():
    rows = m.t5_attempts(m.parse_run_log(RUN_LOG.splitlines(), EST), SINCE, "QFSPORE1", 45.0)
    assert [(r["span_min"], r["within_budget"]) for r in rows] == [(0.4, True), (41.1, True)]
    over = m.t5_attempts(m.parse_run_log(RUN_LOG.splitlines(), EST), SINCE, "QFSPORE1", 40.0)
    assert over[1]["within_budget"] is False


def test_t5_timings_window_and_stage_filter():
    records = [{"stage": "build", "seconds": 2448.0, "finished": "2026-12-16T23:11:07+00:00", "tool_commit": "d3c543b07f77aa"},
               {"stage": "vm_on", "seconds": 180.0, "finished": "2026-12-16T23:19:57+00:00"},
               {"stage": "build", "seconds": 2885.0, "finished": "2026-12-01T14:21:45+00:00"}]
    assert m.t5_timings(records, SINCE) == [
        {"finished": "2026-12-16T23:11:07+00:00", "build_min": 40.8, "tool_commit": "d3c543b07f77"}]


def test_t4_weeks_exclude_spore_and_count_unclosed():
    weeks = m.t4_week_minutes(m.parse_run_log(RUN_LOG.splitlines(), EST), SINCE, re.compile(r"^QFSPORE"))
    assert weeks == {"2026-W51": {"minutes": 0.6, "steps": 1, "unclosed": 1}}


# ---------- token resolution ----------

def _no_credential(monkeypatch):
    monkeypatch.setattr(m.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="protocol=https\nhost=x\n", stderr=""))


def test_token_env_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("QF_MEASURE_TOKEN", "envtok")
    assert m.resolve_token(tmp_path / "missing", "https://g.example") == ("envtok", "QF_MEASURE_TOKEN")


def test_token_file_then_credential_fill(monkeypatch, tmp_path):
    monkeypatch.delenv("QF_MEASURE_TOKEN", raising=False)
    f = tmp_path / "tok"
    f.write_text("filetok\n")
    assert m.resolve_token(f, "https://g.example")[0] == "filetok"
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 0, stdout="protocol=https\nhost=g.example\nusername=bill\npassword=credtok\n", stderr=""))
    assert m.resolve_token(None, "https://g.example") == ("credtok", "git credential fill")


def test_no_token_is_one_line_exit_2(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("QF_MEASURE_TOKEN", raising=False)
    _no_credential(monkeypatch)
    rc = m.main(["pull", "--cache-dir", str(tmp_path)])
    err = capsys.readouterr().err
    assert rc == 2
    assert "QF_MEASURE_TOKEN" in err and "Traceback" not in err
    assert list(tmp_path.iterdir()) == []


# ---------- pull with a fake API ----------

class FakeGitea(m.Gitea):
    PAGES = {
        "/user/repos": [{"full_name": "bill/spore"}, {"full_name": "bill/other"}, {"full_name": "bill/gone"}],
        "/repos/bill/spore/branch_protections": [{"enable_status_check": True, "status_check_contexts": [GATE]}],
        "/repos/bill/other/branch_protections": [{"enable_status_check": False, "status_check_contexts": []}],
        "/repos/bill/spore/pulls?state=closed&sort=recentupdate": [
            {"number": 77, "title": "x", "merged": True, "merged_at": "2026-12-18T17:34:47Z",
             "created_at": "2026-12-18T17:09:18Z", "updated_at": "2026-12-18T17:34:47Z",
             "head": {"sha": "b" * 40}, "merge_commit_sha": "c" * 40, "merged_by": {"login": "bill"}},
            {"number": 5, "title": "old", "merged": True, "merged_at": "2026-12-01T00:00:00Z",
             "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z", "head": {"sha": "d" * 40}},
            {"number": 6, "title": "closed", "merged": False, "merged_at": None,
             "created_at": "2026-12-10T00:00:00Z", "updated_at": "2026-12-10T00:00:00Z", "head": {"sha": "e" * 40}}],
        f"/repos/bill/spore/commits/{'b' * 40}/statuses": [st(GATE, "success", "2026-12-18T17:10:02Z")],
    }

    def __init__(self):
        super().__init__("https://g.example", "SECRET-TOKEN-VALUE")
        self.methods = []

    def get(self, path):
        self.calls += 1
        base, _, query = path.partition("limit=50&page=")
        base = base.rstrip("?&")
        if path.endswith("/branch_protections") and "gone" in path:
            raise m.MeasureError(f"GET {path}: HTTP 404")
        if query and query != "1":
            return []
        return self.PAGES.get(base if query else path, [])


def test_pull_keeps_merged_in_window_and_records_errors():
    cache = m.pull(FakeGitea(), SINCE, None)
    assert list(cache["repos"]) == ["bill/spore"]
    assert [p["number"] for p in cache["repos"]["bill/spore"]["merged_prs"]] == [77]
    assert cache["errors"] == {"bill/gone": "GET /repos/bill/gone/branch_protections: HTTP 404"}
    assert "SECRET-TOKEN-VALUE" not in json.dumps(cache)


def test_main_pull_writes_0600_and_never_prints_the_token(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("QF_MEASURE_TOKEN", "SECRET-TOKEN-VALUE")
    monkeypatch.setattr(m, "Gitea", lambda base, token: FakeGitea())
    assert m.main(["pull", "--cache-dir", str(tmp_path)]) == 0
    out = capsys.readouterr()
    assert "SECRET-TOKEN-VALUE" not in out.out + out.err
    assert "token from QF_MEASURE_TOKEN" in out.out
    (path,) = tmp_path.glob("gitea-pull-*.json")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "SECRET-TOKEN-VALUE" not in path.read_text()


def test_gitea_sends_only_get(monkeypatch):
    seen = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return b"[]"

    def fake_urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url))
        return Resp()

    monkeypatch.setattr(m.urllib.request, "urlopen", fake_urlopen)
    m.Gitea("https://g.example", "t").get("/user/repos")
    assert seen == [("GET", "https://g.example/api/v1/user/repos")]


# ---------- report (no network) ----------

def test_report_from_cache_without_token(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("QF_MEASURE_TOKEN", raising=False)
    _no_credential(monkeypatch)
    cache = {"pulled_at": "2026-12-19T17:13:03Z", "repos": {"bill/spore": {"required_contexts": [GATE], "merged_prs": [
        pr(1, [st(GATE, "pending", "2026-12-18T10:00:00Z"), st(GATE, "success", "2026-12-18T10:01:00Z")])]}},
        "errors": {}}
    (tmp_path / "gitea-pull-20261219T171303Z.json").write_text(json.dumps(cache))
    run_log = tmp_path / "run.log"
    run_log.write_text(RUN_LOG)
    rc = m.main(["report", "--cache-dir", str(tmp_path), "--run-log", str(run_log),
                 "--timings", str(tmp_path / "none.json")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "| bill/spore | 1 | 1 | 1.0 | 1.0 | 1.0 | 0 | 1.0 | 1.0 | — |" in out
    assert "## T5" in out and "## T6" in out


def test_report_without_cache_is_one_line_exit_2(tmp_path, capsys):
    assert m.main(["report", "--cache-dir", str(tmp_path / "empty")]) == 2
    assert "run `pull` first" in capsys.readouterr().err
