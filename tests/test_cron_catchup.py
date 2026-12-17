"""cron_catchup: crontab parsing, which jobs fall in a downtime gap, state handling."""
import fcntl
import json
import os
import subprocess
import time
from datetime import datetime

import pytest

from scripts import cron_catchup
from scripts.cron_catchup import due_in, missed_jobs, parse_crontab, repo_busy

CRONTAB = """\
# uncle-j-telegram-gateway
*/2 * * * * bash poll.sh >> poll.log 2>&1
# uncle-j-session-stats
0 8 * * 0 bash stats.sh >> stats.log 2>&1
# uncle-j-jcodemunch-reindex
0 1 * * * bash reindex.sh >> reindex.log 2>&1
20 2 * * * /opt/backup.sh >> backup.log 2>&1 # gitea-backup
0 * * * * bash hourly.sh
@reboot sleep 120 && python3 cron_catchup.py
SHELL=/bin/bash
# uncle-j-repo-scout
15 4 * * * python3 run.py run >> scout.log 2>&1
"""


def test_parse_keeps_fixed_time_jobs_only():
    names = [j.name for j in parse_crontab(CRONTAB)]
    assert names == ["uncle-j-session-stats", "uncle-j-jcodemunch-reindex",
                     "gitea-backup", "uncle-j-repo-scout"]


def test_parse_keeps_full_command():
    job = next(j for j in parse_crontab(CRONTAB) if j.name == "uncle-j-repo-scout")
    assert job.command == "python3 run.py run >> scout.log 2>&1"


def test_overnight_gap_runs_nightly_jobs_in_schedule_order():
    # 2026-10-17 22:09 (Sat) -> 2026-10-18 08:06 (Sun): stats due Sun 08:00 is in.
    gap = (datetime(2026, 10, 17, 22, 9), datetime(2026, 10, 18, 8, 6))
    order = [j.name for _, j in missed_jobs(parse_crontab(CRONTAB), *gap)]
    assert order == ["uncle-j-jcodemunch-reindex", "gitea-backup",
                     "uncle-j-repo-scout", "uncle-j-session-stats"]


def test_weekly_job_skipped_on_other_days():
    stats = next(j for j in parse_crontab(CRONTAB) if j.name == "uncle-j-session-stats")
    # Fri 22:00 -> Sat 09:00: no Sunday in the gap.
    assert due_in(stats, datetime(2026, 10, 16, 22), datetime(2026, 10, 17, 9)) is None


def test_job_that_ran_before_shutdown_is_not_rerun():
    reindex = next(j for j in parse_crontab(CRONTAB) if j.name == "uncle-j-jcodemunch-reindex")
    # Up until 01:30, back at 07:00: the 01:00 run happened.
    assert due_in(reindex, datetime(2026, 10, 18, 1, 30), datetime(2026, 10, 18, 7)) is None


def test_multi_day_gap_runs_each_job_once():
    gap = (datetime(2026, 10, 10, 23), datetime(2026, 10, 18, 9))
    names = [j.name for _, j in missed_jobs(parse_crontab(CRONTAB), *gap)]
    assert len(names) == len(set(names)) == 4


def test_dow_seven_is_sunday():
    job = parse_crontab("0 8 * * 7 bash x.sh\n")[0]
    assert job.dows == (0,)


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_repo_busy_only_when_off_main_or_dirty(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "f").write_text("a")
    _git(tmp_path, "add", "f")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    assert repo_busy(tmp_path) is None
    (tmp_path / "f").write_text("b")
    assert repo_busy(tmp_path) == "uncommitted changes"
    _git(tmp_path, "checkout", "-q", "--", "f")
    _git(tmp_path, "checkout", "-q", "-b", "feat")
    assert repo_busy(tmp_path) == "on branch feat"


def test_corrupt_state_reads_as_not_done(tmp_path, monkeypatch):
    state = tmp_path / "cron-catchup.json"
    state.write_text('{"boot_id": "ab')
    monkeypatch.setattr(cron_catchup, "STATE", state)
    assert cron_catchup.read_state() == {}
    cron_catchup.write_state({"boot_id": "x"})
    assert cron_catchup.read_state() == {"boot_id": "x"}


def test_disabled_job_is_skipped(tmp_path, monkeypatch, capsys):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "disabled-features").write_text("uncle-j-jcodemunch-reindex\n")
    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(cron_catchup, "STATE", state_dir / "cron-catchup.json")
    monkeypatch.setattr(cron_catchup, "LOCK", state_dir / "cron-catchup.lock")
    monkeypatch.setattr(
        cron_catchup,
        "downtime_gap",
        lambda: ("boot-1", datetime(2026, 10, 17, 22, 9), datetime(2026, 10, 18, 8, 6)),
    )
    monkeypatch.setattr(cron_catchup, "read_crontab", lambda: CRONTAB)

    ran_cmds = []

    class FakeResult:
        returncode = 0

    def fake_run(cmd, **kwargs):
        ran_cmds.append(cmd)
        return FakeResult()

    monkeypatch.setattr(cron_catchup.subprocess, "run", fake_run)

    rc = cron_catchup.main([])
    assert rc == 0
    assert len(ran_cmds) == 3
    assert all("reindex.sh" not in cmd[2] for cmd in ran_cmds)
    out = capsys.readouterr().out
    assert "skip uncle-j-jcodemunch-reindex" in out
    assert "uncle-j-jcodemunch-reindex" not in cron_catchup.read_state()["ran"]


def _fake_runner(ran_cmds):
    class FakeResult:
        returncode = 0

    def fake_run(cmd, **kwargs):
        ran_cmds.append(cmd)
        return FakeResult()

    return fake_run


def _set_mtime(path, dt):
    ts = dt.timestamp()
    os.utime(path, (ts, ts))


def test_heartbeat_gap_runs_missed_jobs(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    hb_dir = tmp_path / "hb"
    hb_dir.mkdir()
    old = hb_dir / "alive-old-boot"
    old.write_text("")
    _set_mtime(old, datetime(2026, 10, 17, 22, 9))
    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(cron_catchup, "read_boot_time", lambda: datetime(2026, 10, 18, 8, 6))
    monkeypatch.setattr(cron_catchup, "read_boot_id", lambda: "hb-boot-1")
    monkeypatch.setattr(cron_catchup, "read_crontab", lambda: CRONTAB)
    ran_cmds = []
    monkeypatch.setattr(cron_catchup.subprocess, "run", _fake_runner(ran_cmds))

    rc = cron_catchup.main([
        "--gap-source", "heartbeat",
        "--heartbeat-dir", str(hb_dir),
        "--state-dir", str(state_dir),
    ])
    assert rc == 0
    assert len(ran_cmds) == 4
    state = json.loads((state_dir / "cron-catchup.json").read_text())
    assert state["boot_id"] == "hb-boot-1"
    assert state["ran"] == [
        "uncle-j-jcodemunch-reindex",
        "gitea-backup",
        "uncle-j-repo-scout",
        "uncle-j-session-stats",
    ]


def test_heartbeat_missing_refuses(tmp_path, monkeypatch, capsys):
    state_dir = tmp_path / "state"
    hb_dir = tmp_path / "missing-hb"
    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(cron_catchup, "read_boot_id", lambda: "hb-boot-missing")
    monkeypatch.setattr(cron_catchup, "read_crontab", lambda: CRONTAB)
    ran_cmds = []
    monkeypatch.setattr(cron_catchup.subprocess, "run", _fake_runner(ran_cmds))

    rc = cron_catchup.main([
        "--gap-source", "heartbeat",
        "--heartbeat-dir", str(hb_dir),
        "--state-dir", str(state_dir),
    ])
    assert rc == 0
    assert ran_cmds == []
    assert not (state_dir / "cron-catchup.json").exists()
    assert "no heartbeat from an earlier boot" in capsys.readouterr().out


def test_heartbeat_newer_than_boot_refuses(tmp_path, monkeypatch, capsys):
    state_dir = tmp_path / "state"
    hb_dir = tmp_path / "hb"
    hb_dir.mkdir()
    old = hb_dir / "alive-old-boot"
    old.write_text("")
    _set_mtime(old, datetime(2026, 10, 18, 9, 0))
    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(cron_catchup, "read_boot_time", lambda: datetime(2026, 10, 18, 8, 6))
    monkeypatch.setattr(cron_catchup, "read_boot_id", lambda: "hb-boot-2")
    monkeypatch.setattr(cron_catchup, "read_crontab", lambda: CRONTAB)
    ran_cmds = []
    monkeypatch.setattr(cron_catchup.subprocess, "run", _fake_runner(ran_cmds))

    rc = cron_catchup.main([
        "--gap-source", "heartbeat",
        "--heartbeat-dir", str(hb_dir),
        "--state-dir", str(state_dir),
    ])
    assert rc == 0
    assert ran_cmds == []
    assert not (state_dir / "cron-catchup.json").exists()
    assert "refusing catch-up" in capsys.readouterr().out


def test_same_boot_twice_noop_heartbeat(tmp_path, monkeypatch, capsys):
    state_dir = tmp_path / "state"
    hb_dir = tmp_path / "hb"
    hb_dir.mkdir()
    old = hb_dir / "alive-old-boot"
    old.write_text("")
    _set_mtime(old, datetime(2026, 10, 17, 22, 9))
    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(cron_catchup, "read_boot_time", lambda: datetime(2026, 10, 18, 8, 6))
    monkeypatch.setattr(cron_catchup, "read_boot_id", lambda: "hb-boot-3")
    monkeypatch.setattr(cron_catchup, "read_crontab", lambda: CRONTAB)
    ran_cmds = []
    monkeypatch.setattr(cron_catchup.subprocess, "run", _fake_runner(ran_cmds))

    args = [
        "--gap-source", "heartbeat",
        "--heartbeat-dir", str(hb_dir),
        "--state-dir", str(state_dir),
    ]
    assert cron_catchup.main(args) == 0
    assert len(ran_cmds) == 4
    capsys.readouterr()

    assert cron_catchup.main(args) == 0
    assert len(ran_cmds) == 4
    assert "already caught up for this boot" in capsys.readouterr().out


def test_runner_update_runs_first():
    tab = """\
# first-job
0 1 * * * bash first.sh
# agent-runner-update
0 4 * * * bash update.sh
# third-job
0 3 * * * bash third.sh
"""
    gap = (datetime(2026, 10, 17, 22, 0), datetime(2026, 10, 18, 8, 0))
    order = [j.name for _, j in missed_jobs(parse_crontab(tab), *gap)]
    assert order == ["agent-runner-update", "first-job", "third-job"]


def test_equal_due_keeps_crontab_order():
    tab = """\
# job-alpha
0 2 * * * bash alpha.sh
# job-beta
0 2 * * * bash beta.sh
# job-gamma
0 2 * * * bash gamma.sh
"""
    gap = (datetime(2026, 10, 17, 22, 0), datetime(2026, 10, 18, 8, 0))
    order = [j.name for _, j in missed_jobs(parse_crontab(tab), *gap)]
    assert order == ["job-alpha", "job-beta", "job-gamma"]


def test_job_lock_held_skipped_and_logged(tmp_path, monkeypatch, capsys):
    state_dir = tmp_path / "state"
    lock_path = tmp_path / "scout-run.lock"
    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(cron_catchup, "JOB_LOCKS", {"uncle-j-repo-scout": lambda _r: lock_path})
    monkeypatch.setattr(
        cron_catchup,
        "downtime_gap",
        lambda: ("boot-lock", datetime(2026, 10, 17, 22, 9), datetime(2026, 10, 18, 8, 6)),
    )
    monkeypatch.setattr(cron_catchup, "read_crontab", lambda: CRONTAB)
    ran_cmds = []
    monkeypatch.setattr(cron_catchup.subprocess, "run", _fake_runner(ran_cmds))

    with open(lock_path, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            rc = cron_catchup.main(["--state-dir", str(state_dir)])
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)

    assert rc == 0
    assert len(ran_cmds) == 3
    assert all("run.py" not in cmd[2] for cmd in ran_cmds)
    out = capsys.readouterr().out
    assert "skip uncle-j-repo-scout" in out
    assert "its lock is held" in out
    state = json.loads((state_dir / "cron-catchup.json").read_text())
    assert state["skipped"] == ["uncle-j-repo-scout"]


def test_touch_heartbeat_creates_file(tmp_path, monkeypatch):
    hb_dir = tmp_path / "nested" / "dir"
    monkeypatch.setattr(cron_catchup, "read_boot_id", lambda: "boot-xyz")
    rc = cron_catchup.main(["--touch-heartbeat", "--heartbeat-dir", str(hb_dir)])
    assert rc == 0
    assert (hb_dir / "alive-boot-xyz").exists()


def test_heartbeat_ticks_after_boot_do_not_hide_gap(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    hb_dir = tmp_path / "hb"
    hb_dir.mkdir()
    old = hb_dir / "alive-OLD"
    cur = hb_dir / "alive-CUR"
    old.write_text("")
    cur.write_text("")
    _set_mtime(old, datetime(2026, 10, 18, 2, 0))
    _set_mtime(cur, datetime(2026, 10, 18, 8, 10))

    tab = "# nightly-0300\n0 3 * * * bash three.sh\n"
    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(cron_catchup, "read_boot_time", lambda: datetime(2026, 10, 18, 8, 6))
    monkeypatch.setattr(cron_catchup, "read_boot_id", lambda: "CUR")
    monkeypatch.setattr(cron_catchup, "read_crontab", lambda: tab)
    ran_cmds = []
    monkeypatch.setattr(cron_catchup.subprocess, "run", _fake_runner(ran_cmds))

    rc = cron_catchup.main([
        "--gap-source", "heartbeat",
        "--heartbeat-dir", str(hb_dir),
        "--state-dir", str(state_dir),
    ])
    assert rc == 0
    assert len(ran_cmds) == 1
    assert "three.sh" in ran_cmds[0][2]


def test_touch_heartbeat_keeps_five(tmp_path, monkeypatch):
    hb_dir = tmp_path / "hb"
    hb_dir.mkdir()
    for i in range(7):
        p = hb_dir / f"alive-b{i}"
        p.write_text("")
        os.utime(p, (1000 + i * 100, 1000 + i * 100))

    monkeypatch.setattr(cron_catchup, "read_boot_id", lambda: "CUR")
    rc = cron_catchup.main(["--touch-heartbeat", "--heartbeat-dir", str(hb_dir)])
    assert rc == 0

    remaining = {p.name for p in hb_dir.glob("alive-*")}
    assert len(remaining) == 5
    assert "alive-CUR" in remaining
    assert remaining == {"alive-CUR", "alive-b3", "alive-b4", "alive-b5", "alive-b6"}


def test_last_heartbeat_before_boot_ignores_current_boot(tmp_path):
    hb_dir = tmp_path / "hb"
    hb_dir.mkdir()
    cur = hb_dir / "alive-CUR"
    cur.write_text("")
    _set_mtime(cur, datetime(2026, 10, 18, 8, 10))
    assert cron_catchup.last_heartbeat_before_boot(hb_dir, "CUR") is None

    old1 = hb_dir / "alive-OLD1"
    old2 = hb_dir / "alive-OLD2"
    old1.write_text("")
    old2.write_text("")
    _set_mtime(old1, datetime(2026, 10, 18, 1, 0))
    _set_mtime(old2, datetime(2026, 10, 18, 2, 0))
    assert cron_catchup.last_heartbeat_before_boot(hb_dir, "CUR") == datetime(2026, 10, 18, 2, 0)


def test_resume_after_crash_skips_completed_jobs(tmp_path, monkeypatch, capsys):
    tab = """\
# job-a
0 1 * * * bash a.sh
# job-b
0 2 * * * bash b.sh
"""
    state_dir = tmp_path / "state"
    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(
        cron_catchup,
        "downtime_gap",
        lambda: ("boot-resume", datetime(2026, 10, 17, 22, 0), datetime(2026, 10, 18, 8, 0)),
    )
    monkeypatch.setattr(cron_catchup, "read_crontab", lambda: tab)

    ran_first = []

    class FakeResult:
        returncode = 0

    def crash_on_b(cmd, **kwargs):
        ran_first.append(cmd)
        if "b.sh" in cmd[2]:
            raise RuntimeError("injected crash")
        return FakeResult()

    monkeypatch.setattr(cron_catchup.subprocess, "run", crash_on_b)
    with pytest.raises(RuntimeError, match="injected crash"):
        cron_catchup.main(["--state-dir", str(state_dir)])

    assert len(ran_first) == 2
    partial = json.loads((state_dir / "cron-catchup.json").read_text())
    assert partial["boot_id"] == "boot-resume"
    assert partial["complete"] is False
    assert partial["done"] == ["job-a"]
    assert partial["ran"] == ["job-a"]

    capsys.readouterr()
    ran_second = []
    monkeypatch.setattr(cron_catchup.subprocess, "run", _fake_runner(ran_second))
    rc = cron_catchup.main(["--state-dir", str(state_dir)])
    assert rc == 0
    assert len(ran_second) == 1
    assert "b.sh" in ran_second[0][2]
    assert "skip job-a: already ran this boot" in capsys.readouterr().out

    final = json.loads((state_dir / "cron-catchup.json").read_text())
    assert final["complete"] is True
    assert final["done"] == ["job-a", "job-b"]
    assert final["ran"] == ["job-a", "job-b"]


def test_lock_probe_unreadable_is_skipped_not_crash(tmp_path, monkeypatch, capsys):
    if os.geteuid() == 0:
        pytest.skip("root bypasses file permissions")
    state_dir = tmp_path / "state"
    lock_path = tmp_path / "scout-run.lock"
    lock_path.write_text("")
    os.chmod(lock_path, 0o000)

    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(cron_catchup, "JOB_LOCKS", {"uncle-j-repo-scout": lambda _r: lock_path})
    monkeypatch.setattr(
        cron_catchup,
        "downtime_gap",
        lambda: ("boot-perm", datetime(2026, 10, 17, 22, 9), datetime(2026, 10, 18, 8, 6)),
    )
    monkeypatch.setattr(cron_catchup, "read_crontab", lambda: CRONTAB)
    ran_cmds = []
    monkeypatch.setattr(cron_catchup.subprocess, "run", _fake_runner(ran_cmds))

    try:
        rc = cron_catchup.main(["--state-dir", str(state_dir)])
    finally:
        os.chmod(lock_path, 0o600)

    assert rc == 0
    assert len(ran_cmds) == 3
    assert all("run.py" not in cmd[2] for cmd in ran_cmds)
    out = capsys.readouterr().out
    assert "skip uncle-j-repo-scout" in out
    assert "cannot probe lock" in out
    state = json.loads((state_dir / "cron-catchup.json").read_text())
    assert state["skipped"] == ["uncle-j-repo-scout"]


def test_future_heartbeat_ignored(tmp_path):
    hb_dir = tmp_path / "hb"
    hb_dir.mkdir()
    old = hb_dir / "alive-OLD"
    bad = hb_dir / "alive-BAD"
    old.write_text("")
    bad.write_text("")
    _set_mtime(old, datetime(2026, 10, 18, 2, 0))
    _set_mtime(bad, datetime(2026, 10, 18, 12, 0))
    boot_time = datetime(2026, 10, 18, 8, 0)
    assert cron_catchup.last_heartbeat_before_boot(hb_dir, "CUR", boot_time) == datetime(2026, 10, 18, 2, 0)


def test_prune_never_deletes_current_boot(tmp_path, monkeypatch):
    hb_dir = tmp_path / "hb"
    hb_dir.mkdir()
    now = time.time()
    for i in range(5):
        p = hb_dir / f"alive-b{i}"
        p.write_text("")
        os.utime(p, (now + 1000 + i * 100, now + 1000 + i * 100))

    monkeypatch.setattr(cron_catchup, "read_boot_id", lambda: "CUR")
    rc = cron_catchup.main(["--touch-heartbeat", "--heartbeat-dir", str(hb_dir)])
    assert rc == 0

    remaining = {p.name for p in hb_dir.glob("alive-*")}
    assert remaining == {"alive-CUR", "alive-b1", "alive-b2", "alive-b3", "alive-b4"}


def test_gap_check_uses_epoch():
    assert cron_catchup._gap_nonpositive(1793511000.0, 1793513400.0) is False
    assert cron_catchup._gap_nonpositive(1793513400.0, 1793513400.0) is True
    assert cron_catchup._gap_nonpositive(1793513400.0, 1793511000.0) is True
