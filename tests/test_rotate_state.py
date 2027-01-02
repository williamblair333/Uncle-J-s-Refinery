import fcntl
import gzip
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/rotate_state.py"
sys.path.insert(0, str(SCRIPT.parent))
import rotate_state  # noqa: E402

PAYLOAD = b"original log data\n" * 100
JSONL_PAYLOAD = '{"event":"old"}\n' * 100


@pytest.fixture
def rotation(tmp_path):
    root = tmp_path / "repo"
    home = tmp_path / "home"
    config = tmp_path / "rotation.txt"
    (root / "state").mkdir(parents=True)
    (home / ".claude/state").mkdir(parents=True)
    def run(rules, *args):
        # Built at call time, so a PATH set later (the fake crontab) reaches the script. Built once at
        # fixture time, it ran the real crontab and rewrote the live qf-state-rotation line (2026-12-05).
        env = {**os.environ, "QF_ROT_ROOT": str(root), "QF_ROT_HOME": str(home),
               "QF_ROT_CONFIG": str(config)}
        config.write_text(rules)
        result = subprocess.run([sys.executable, str(SCRIPT), *args], env=env,
                                capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    return root / "state", home / ".claude/state", run


def test_parse_jsonl_rule_and_reject_unknown_kind():
    assert rotate_state.parse_rule("jsonl state/feed.jsonl 5M 6".split()) == (
        "jsonl", "state/feed.jsonl", 5 * 1024**2, 6)
    with pytest.raises(ValueError):
        rotate_state.parse_rule("unknown state/feed.jsonl 5M 6".split())


@pytest.fixture
def jsonl_rotation(rotation):
    state, home_state, _ = rotation
    return rotate_state.Rotation(state.parent, home_state.parents[1], False,
                                 state / ".rotate.lock")


def test_jsonl_rule_rotates_by_rename(rotation, jsonl_rotation, monkeypatch):
    state, _, _ = rotation
    feed = state / "feed.jsonl"
    feed.write_text(JSONL_PAYLOAD)
    monkeypatch.setattr(rotate_state.time, "sleep", lambda _: None)

    jsonl_rotation.apply(*rotate_state.parse_rule("jsonl state/feed.jsonl 1K 6".split()))

    assert not jsonl_rotation.failed
    assert not feed.exists()
    assert not (state / "feed.jsonl.rotating").exists()
    archive, = state.glob("feed.jsonl.*.gz")
    assert re.fullmatch(r"feed\.jsonl\.[0-9]{8}\.gz", archive.name)
    assert gzip.decompress(archive.read_bytes()) == JSONL_PAYLOAD.encode()


def test_jsonl_rotation_preserves_writes_during_grace(rotation, jsonl_rotation, monkeypatch):
    state, _, _ = rotation
    feed = state / "feed.jsonl"
    feed.write_text(JSONL_PAYLOAD)
    late_line = '{"event":"late"}\n'
    live_line = '{"event":"live"}\n'

    with feed.open("a") as writer:
        def append_during_grace(_):
            assert not feed.exists()
            assert (state / "feed.jsonl.rotating").exists()
            writer.write(late_line)
            writer.flush()
            with feed.open("a") as new_writer:
                new_writer.write(live_line)

        monkeypatch.setattr(rotate_state.time, "sleep", append_during_grace)
        jsonl_rotation.apply("jsonl", "state/feed.jsonl", 1024, 6)

    assert not jsonl_rotation.failed
    archive, = state.glob("feed.jsonl.*.gz")
    assert gzip.decompress(archive.read_bytes()) == (JSONL_PAYLOAD + late_line).encode()
    assert feed.read_text() == live_line
    assert not (state / "feed.jsonl.rotating").exists()


def test_jsonl_rotation_finishes_one_that_was_cut_off(rotation, jsonl_rotation, monkeypatch):
    state, _, _ = rotation
    feed = state / "feed.jsonl"
    rotating = state / "feed.jsonl.rotating"
    feed.write_text(JSONL_PAYLOAD)
    rotating.write_text('{"event":"previous rotation"}\n')
    monkeypatch.setattr(rotate_state.time, "sleep", lambda _: None)
    rule = ("jsonl", "state/feed.jsonl", 1024, 6)

    jsonl_rotation.apply(*rule)

    assert not jsonl_rotation.failed
    assert not rotating.exists()
    archive, = state.glob("feed.jsonl.*.gz")
    assert gzip.decompress(archive.read_bytes()) == b'{"event":"previous rotation"}\n'
    assert feed.read_text() == JSONL_PAYLOAD

    jsonl_rotation.apply(*rule)   # the next night

    assert not feed.exists()
    assert {gzip.decompress(path.read_bytes()) for path in state.glob("feed.jsonl.*.gz")} == {
        b'{"event":"previous rotation"}\n', JSONL_PAYLOAD.encode()}


@pytest.mark.parametrize("live", ['{"event":"live"}\n', None])
def test_a_cut_off_rotation_is_finished_with_a_small_live_feed_or_none(rotation, live):
    state, _, run = rotation
    feed = state / "feed.jsonl"
    rotating = state / "feed.jsonl.rotating"
    rotating.write_text(JSONL_PAYLOAD)
    if live:
        feed.write_text(live)
    rule = "jsonl state/feed.jsonl 5M 6\n"

    assert f"would rotate {feed}" in run(rule, "--check")
    assert rotating.read_text() == JSONL_PAYLOAD
    assert not list(state.glob("*.gz"))

    run(rule)
    assert run(rule) == ""   # the night after has nothing left to do

    assert not rotating.exists()
    archive, = state.glob("feed.jsonl.*.gz")
    assert gzip.decompress(archive.read_bytes()) == JSONL_PAYLOAD.encode()
    assert (feed.read_text() if feed.exists() else None) == live


def test_jsonl_rotation_reports_a_leftover_that_is_no_file(rotation, jsonl_rotation, capsys):
    state, _, _ = rotation
    feed = state / "feed.jsonl"
    feed.write_text(JSONL_PAYLOAD)
    (state / "elsewhere").write_text("keep")
    (state / "feed.jsonl.rotating").symlink_to(state / "elsewhere")

    jsonl_rotation.apply("jsonl", "state/feed.jsonl", 1024, 6)

    assert jsonl_rotation.failed
    assert "is no regular file" in capsys.readouterr().err
    assert feed.read_text() == JSONL_PAYLOAD
    assert (state / "elsewhere").read_text() == "keep"


@pytest.mark.parametrize("check", [False, True])
def test_jsonl_under_limit_and_check_mode(rotation, check):
    state, _, run = rotation
    feed = state / "feed.jsonl"
    feed.write_text(JSONL_PAYLOAD)
    before = feed.stat()

    if check:
        assert f"would rotate {feed}" in run("jsonl state/feed.jsonl 1K 6\n", "--check")
        assert list(state.iterdir()) == [feed]
    else:
        assert run("jsonl state/feed.jsonl 5M 6\n") == ""
        assert set(state.iterdir()) == {feed, state / ".rotate.lock"}
    assert feed.stat().st_ino == before.st_ino
    assert feed.stat().st_mtime_ns == before.st_mtime_ns
    assert feed.read_text() == JSONL_PAYLOAD


def test_rotate_over_limit_and_leave_small_log(rotation):
    state, _, run = rotation
    large = state / "large.log"
    large.write_bytes(PAYLOAD)
    inode = large.stat().st_ino
    small = state / "small.log"
    small.write_bytes(b"small")
    small_stat = small.stat()

    run("# Rotate logs larger than one KiB\nfile state/*.log 1K 3\n")

    archive, = state.glob("large.log.*.gz")
    assert re.fullmatch(r"large\.log\.[0-9]{8}\.gz", archive.name)
    assert gzip.decompress(archive.read_bytes()) == PAYLOAD
    assert large.stat().st_size == 0
    assert large.stat().st_ino == inode
    assert small.read_bytes() == b"small"
    assert small.stat().st_mtime_ns == small_stat.st_mtime_ns


def test_keep_two_archives_and_leave_decoys(rotation):
    state, _, run = rotation
    log = state / "log"
    log.write_bytes(PAYLOAD)
    oldest = state / "log.20000101.gz"
    newer = state / "log.20000101-090000.gz"
    decoys = [state / f"log.{suffix}" for suffix in
              ("20000101.txt", "2000010.gz", "20000101-09000.gz", "20000101.gz.bak")]
    for entry in [oldest, newer, *decoys]:
        entry.touch()

    run("file state/log 1K 2\n")

    assert not oldest.exists()
    assert newer.exists()
    assert all(entry.exists() for entry in decoys)
    assert len([p for p in state.iterdir() if re.fullmatch(
        r"log\.[0-9]{8}(?:-[0-9]{6})?\.gz", p.name)]) == 2


def test_same_day_archive_uses_time_suffix(rotation):
    state, _, run = rotation
    log = state / "log"
    for payload in (PAYLOAD, PAYLOAD.upper(), PAYLOAD[::-1]):
        log.write_bytes(payload)
        run("file state/log 1K 3\n")

    archives = list(state.glob("log.*.gz"))
    assert sum(bool(re.fullmatch(r"log\.[0-9]{8}-[0-9]{6}\.gz", p.name))
               for p in archives) == 2
    assert {gzip.decompress(p.read_bytes()) for p in archives} == {
        PAYLOAD, PAYLOAD.upper(), PAYLOAD[::-1]
    }


def test_expire_only_old_regular_files(rotation):
    state, _, run = rotation
    directory = state / "agy-logs"
    directory.mkdir()
    old = directory / "old"
    recent = directory / "recent"
    protected = directory / "feed.jsonl"
    subdir = directory / "subdir"
    subdir.mkdir()
    nested = subdir / "nested"
    for path in (old, recent, protected, nested):
        path.touch()
    link = directory / "link"
    link.symlink_to(nested)
    past = time.time() - 31 * 86400
    for path in (old, protected, nested, subdir, link):
        os.utime(path, (past, past), follow_symlinks=False)

    output = run("dir state/agy-logs 30d -\n")

    assert not old.exists()
    assert all(path.exists() for path in (recent, protected, subdir, nested))
    assert link.is_symlink()
    assert f"denied {protected}" in output


def test_denied_paths_and_resolved_alias(rotation):
    state, home_state, run = rotation
    paths = [state / "feed.jsonl", state / "hook-blocks.log",
             state / "hook-blocks.log.20000101.gz", home_state / "self-work.jsonl",
             home_state / "self-work.jsonl.old"]
    for path in paths:
        path.write_bytes(PAYLOAD)
    alias = state / "alias.log"
    alias.symlink_to(paths[1])

    output = run("file state/feed.jsonl 1K 3\n"
                 "file state/hook-blocks.log* 1K 3\n"
                 "file ~/.claude/state/self-work.jsonl* 1K 3\n"
                 "file state/alias.log 1K 3\n")

    for path in [*paths, alias]:
        assert f"denied {path}" in output.splitlines()
        assert path.read_bytes() == PAYLOAD


def test_jsonl_rule_denies_protected_self_work_feed(rotation):
    _, home_state, run = rotation
    feed = home_state / "self-work.jsonl"
    feed.write_text(JSONL_PAYLOAD)

    output = run("jsonl ~/.claude/state/self-work.jsonl 1K 6\n")

    assert f"denied {feed}" in output.splitlines()
    assert list(home_state.iterdir()) == [feed]
    assert feed.read_text() == JSONL_PAYLOAD


def test_check_preserves_paths_sizes_and_mtimes(rotation):
    state, _, run = rotation
    log = state / "log"
    log.write_bytes(PAYLOAD)
    (state / "log.20000101.gz").touch()
    directory = state / "agy-logs"
    directory.mkdir()
    old = directory / "old"
    old.touch()
    os.utime(old, (0, 0))

    def snapshot():
        return {p: (p.stat().st_size, p.stat().st_mtime_ns)
                for p in [state, *state.rglob("*")]}

    before = snapshot()
    output = run("file state/log 1K 1\ndir state/agy-logs 30d -\n", "--check")

    assert "would rotate" in output
    assert output.count("would delete") == 2
    assert snapshot() == before
    assert log.read_bytes() == PAYLOAD


def test_open_append_writer_keeps_writing_after_rotation(rotation):
    state, _, run = rotation
    log = state / "writer.log"
    with log.open("ab", buffering=0) as writer:
        writer.write(PAYLOAD)
        run("file state/writer.log 1K 3\n")
        writer.write(b"after rotation\n")
    assert log.read_bytes() == b"after rotation\n"


@pytest.mark.parametrize("args", [(), ("--check",)])
def test_lock_contention_skips_rotation(rotation, args):
    state, _, run = rotation
    log = state / "log"
    log.write_bytes(PAYLOAD)
    with (state / ".rotate.lock").open("wb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert run("file state/log 1K 3\n", *args) == ""
    assert log.read_bytes() == PAYLOAD


def test_print_cron(rotation):
    state, _, run = rotation
    line, = run("", "--print-cron").splitlines()
    assert line.startswith("50 4 * * * ")
    assert str(state.parent / "scripts/rotate_state.py") in line
    assert f">> {state / 'qf-state-rotation.log'} 2>&1 # qf-state-rotation" in line
    assert line.endswith("# qf-state-rotation")


FAKE_CRONTAB = """#!/bin/sh
# Stands in for crontab: -l prints $TABLE, - replaces it from stdin.
case "$1" in
  -l) cat "$TABLE" ;;
  -) cat > "$TABLE" ;;
esac
"""


@pytest.fixture
def fake_crontab(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "crontab").write_text(FAKE_CRONTAB)
    (bin_dir / "crontab").chmod(0o755)
    table = tmp_path / "table"
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("TABLE", str(table))
    assert shutil.which("crontab") == str(bin_dir / "crontab"), "the real crontab would be used"
    yield table
    assert table.exists(), "the fake crontab was never called"


OTHERS = ("7 6 * * 1 python3 /r/scripts/qf_weekly_digest.py >> /r/state/d.log 2>&1 # qf-weekly-digest\n"
          "30 2 * * * /r/scripts/memweave nightly # keep\n")


def test_install_cron_replaces_an_old_line_and_keeps_every_other_job(rotation, fake_crontab):
    state, _, run = rotation
    old = "50 4 * * * PATH=/usr/local/bin:/usr/bin:/bin python3 /old/rotate_state.py # qf-state-rotation\n"
    fake_crontab.write_text(OTHERS[:OTHERS.index("\n") + 1] + old + OTHERS[OTHERS.index("\n") + 1:])
    out = run("", "--install-cron")
    new, = run("", "--print-cron").splitlines()
    assert "cron line updated" in out
    assert fake_crontab.read_text() == OTHERS[:OTHERS.index("\n") + 1] + new + "\n" + OTHERS[OTHERS.index("\n") + 1:]


def test_install_cron_leaves_the_current_line_alone(rotation, fake_crontab):
    _, _, run = rotation
    new, = run("", "--print-cron").splitlines()
    fake_crontab.write_text(OTHERS + new + "\n")
    assert "already present" in run("", "--install-cron")
    assert fake_crontab.read_text() == OTHERS + new + "\n"


def test_install_cron_adds_the_line_once(rotation, fake_crontab):
    _, _, run = rotation
    fake_crontab.write_text(OTHERS.rstrip("\n"))  # no trailing newline
    run("", "--install-cron")
    new, = run("", "--print-cron").splitlines()
    assert fake_crontab.read_text() == OTHERS + new + "\n"
    run("", "--install-cron")
    assert fake_crontab.read_text().count("# qf-state-rotation") == 1


def test_install_cron_collapses_duplicate_tagged_lines(rotation, fake_crontab):
    _, _, run = rotation
    old = "50 4 * * * python3 /old/rotate_state.py # qf-state-rotation\n"
    fake_crontab.write_text(old + OTHERS + old)
    run("", "--install-cron")
    new, = run("", "--print-cron").splitlines()
    assert fake_crontab.read_text() == new + "\n" + OTHERS


def test_the_size_report_works_without_fcntl(tmp_path):
    """Windows has no fcntl, and the health check asks for the report there too."""
    (tmp_path / "state").mkdir()
    (tmp_path / "rules").write_text("")
    env = {**os.environ, "QF_ROT_ROOT": str(tmp_path), "QF_ROT_HOME": str(tmp_path),
           "QF_ROT_CONFIG": str(tmp_path / "rules")}
    # None in sys.modules makes the import fail, also where fcntl is built into the interpreter.
    code = ("import runpy, sys; sys.modules['fcntl'] = None; sys.argv = sys.argv[1:]; "
            "runpy.run_path(sys.argv[0], run_name='__main__')")
    result = subprocess.run([sys.executable, "-c", code, str(SCRIPT), "--uncovered"], env=env,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
