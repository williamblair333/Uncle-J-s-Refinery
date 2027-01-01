"""Exercise dream-pull with a private checkout, source tree, and alert command."""

import fcntl
import os
import shutil
import subprocess
import time
from datetime import date, timedelta
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/dream-pull.sh"
# The pull fixture sets these for each test: a value read at load goes stale at midnight.
TODAY = DREAM = HELD = None
REFUSAL = "dream-pull: refused {} entries; see state/dream-pull.log"


class Pull:
    def __init__(self, root):
        self.root = root
        self.script = root / "scripts" / SCRIPT.name
        self.script.parent.mkdir()
        shutil.copyfile(SCRIPT, self.script)
        self.home = root / "bill"
        source = root / "uj-notify"
        self.dreams = source / ".claude/dreaming-output"
        self.held = source / "state/dream-pending-review"
        self.out = self.home / ".claude/dreaming-output"
        self.memory = self.home / ".uncle-j-memory/memory"
        self.state = root / "state"
        self.pending = self.state / "dream-pending-review"
        self.log = self.state / "dream-pull.log"
        self.last_run = self.state / "dreaming-last-run.txt"
        self.dreams.mkdir(parents=True)
        self.held.mkdir(parents=True)
        self.alerts = root / "alerts"
        alert = root / "alert.sh"
        alert.write_text('printf "%s\\n" "$1" >> "$ALERT_FILE"\n')
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "DREAM_PULL_SRC_HOME": str(source),
            "DREAM_PULL_SRC_UID": str(os.getuid()),
            "DREAM_PULL_MAX_FILES": "20",
            "DREAM_PULL_SRC_STATE": str(source / "state"),
            "DREAM_PULL_OUT_DIR": str(self.out),
            "DREAM_PULL_MEMWEAVE": str(self.memory),
            "DREAM_PULL_PENDING": str(self.pending),
            "DREAM_PULL_MAX_BYTES": "1048576",
            "DREAM_PULL_STALE_HOURS": "26",
            "DREAM_PULL_ALERT": f'bash "{alert}"',
            "ALERT_FILE": str(self.alerts),
        }

    def run(self, *args, status=0):
        result = subprocess.run(
            ["bash", str(self.script), *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == status, result.stdout + result.stderr
        return result.stderr if status else result.stdout


def dated(name):
    """Fill in a parametrized filename; parameters are built at load, before the date is read."""
    return name.format(today=TODAY, tomorrow=TODAY + timedelta(days=1))


@pytest.fixture
def pull(tmp_path):
    global TODAY, DREAM, HELD
    TODAY = date.today()
    DREAM = f"dream-{TODAY}.md"
    HELD = f"held-{TODAY}T0000.md"
    return Pull(tmp_path)


@pytest.mark.parametrize("days", [0, 1])
def test_last_run_uses_source_time_even_for_identical_copy(pull, days):
    pull.env["DREAM_PULL_STALE_HOURS"] = "72"
    source = pull.dreams / f"dream-{TODAY - timedelta(days=days)}.md"
    source.write_text("Dream")
    stamp = int(time.time()) - days * 86400 - 7200
    os.utime(source, (stamp, stamp))
    for _ in range(2):
        pull.run()
        assert pull.last_run.read_text() == time.strftime("%Y-%m-%dT%H:%M:%SZ\n", time.gmtime(stamp))
        # Same age input as check_dreaming_runtime in healthcheck.sh.
        assert int(subprocess.check_output(["stat", "-c", "%Y", pull.last_run])) == stamp
        pull.last_run.unlink()


def test_last_run_never_regresses(pull):
    source = pull.dreams / DREAM
    source.write_text("Dream")
    pull.run()
    before = pull.last_run.read_bytes(), pull.last_run.stat().st_mtime_ns
    os.utime(source, (1, 1))
    pull.run()
    assert (pull.last_run.read_bytes(), pull.last_run.stat().st_mtime_ns) == before


def test_pull_and_idempotence(pull):
    dream = b"# Dream\n\n$(touch \"$HOME/.claude/CLAUDE.md\")\n"
    held = b"# Held playbooks\n"
    (pull.dreams / DREAM).write_bytes(dream)
    os.utime(pull.dreams / DREAM, (1, 1))
    (pull.held / HELD).write_bytes(held)

    pull.run()

    expected = {pull.out / DREAM: dream, pull.memory / DREAM: dream, pull.pending / HELD: held}
    for path, body in expected.items():
        assert path.read_bytes() == body
    before = {path: path.stat().st_mtime_ns for path in expected}
    pull.run()

    assert {path: path.stat().st_mtime_ns for path in expected} == before
    first, second = pull.log.read_text().splitlines()
    assert "copied=3" in first
    assert "copied=0" in second
    assert not (pull.home / ".claude/CLAUDE.md").exists()
    assert not pull.alerts.exists()


@pytest.mark.parametrize(
    "kind, name, reason",
    [
        ("symlink", "held-{today}T0000.md", "regular file"),
        ("directory", "held-{today}T0000.md", "regular file"),
        ("fifo", "held-{today}T0000.md", "regular file"),
        ("file", "held-{today}T08:20.md", "unexpected filename"),
        ("file", "held-{today}T0000.md.bak", "unexpected filename"),
        ("file", "held-{today}T0000.md", "exceeds 4 bytes"),
    ],
)
def test_refusal_alerts_and_keeps_copying(pull, kind, name, reason):
    name = dated(name)
    good = pull.dreams / DREAM
    good.write_bytes(b"good")
    other_held = "held-" + str(TODAY - timedelta(days=1)) + "T0820.md"
    (pull.held / other_held).write_bytes(b"held")
    refused = pull.held / name
    if kind == "symlink":
        refused.symlink_to(good)
    elif kind == "directory":
        refused.mkdir()
    elif kind == "fifo":
        os.mkfifo(refused)
    else:
        refused.write_bytes(b"large")
    pull.env["DREAM_PULL_MAX_BYTES"] = "4"

    pull.run()

    assert (pull.out / DREAM).read_bytes() == b"good"
    assert (pull.memory / DREAM).read_bytes() == b"good"
    assert (pull.pending / other_held).read_bytes() == b"held"
    assert not (pull.pending / name).exists()
    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(1)]
    message, = pull.log.read_text().splitlines()
    assert "refused" in message and name in message and reason in message


@pytest.mark.parametrize("missing", [False, True])
def test_stale_or_missing_alert_once_per_day(pull, missing):
    pull.state.mkdir()
    pull.last_run.write_text("1970-01-01T00:00:01Z\n")
    os.utime(pull.last_run, (1, 1))
    if missing:
        pull.dreams.rmdir()
    else:
        dream = pull.dreams / f"dream-{TODAY - timedelta(days=2)}.md"
        dream.write_text("Old dream with a fresh mtime")

    pull.run(status=1)
    pull.run(status=1)

    assert pull.alerts.read_text().splitlines() == ["dream output missing or stale"]
    assert pull.last_run.stat().st_mtime == 1
    assert pull.last_run.read_text() == "1970-01-01T00:00:01Z\n"
    assert len(pull.log.read_text().splitlines()) == 2


def test_disabled_exits_without_copying(pull):
    pull.state.mkdir()
    (pull.state / "disabled-features").write_text("dream-pull\n")
    (pull.dreams / DREAM).write_text("Dream")

    pull.run()

    assert "disabled" in pull.log.read_text()
    assert not pull.out.exists()
    assert not pull.alerts.exists()


@pytest.fixture
def cron_table(pull):
    bin_dir = pull.root / "bin"
    bin_dir.mkdir()
    table = pull.root / "crontab"
    crontab = bin_dir / "crontab"
    crontab.write_text(
        '#!/bin/bash\n'
        'case "$1" in\n'
        '  -l)\n'
        '    if [[ -n "${CRON_READ_ERROR:-}" ]]; then\n'
        '      printf "%s\\n" "$CRON_READ_ERROR" >&2\n'
        '      exit 1\n'
        '    fi\n'
        '    if [[ ! -e "$CRON_TABLE" ]]; then\n'
        '      echo "no crontab for bill" >&2\n'
        '      exit 1\n'
        '    fi\n'
        '    cat "$CRON_TABLE" ;;\n'
        '  -)\n'
        '    if [[ "${CRON_DROP_LINE:-}" == 1 ]]; then\n'
        '      tail -n +2 > "$CRON_TABLE"\n'
        '    else\n'
        '      cat > "$CRON_TABLE"\n'
        '    fi ;;\n'
        '  *)\n'
        '    if [[ "${CRON_FAIL_RESTORE:-}" == 1 ]]; then\n'
        '      echo "cannot restore spool" >&2\n'
        '      exit 1\n'
        '    fi\n'
        '    cat "$1" > "$CRON_TABLE" ;;\n'
        'esac\n'
    )
    crontab.chmod(0o755)
    pull.env["CRON_TABLE"] = str(table)
    pull.env["PATH"] = f"{bin_dir}:{pull.env['PATH']}"
    return table


def test_install_cron_preserves_existing_jobs_and_adds_tag_once(pull, cron_table):
    existing = "0 7 * * * other-job # keep"
    cron_table.write_text(existing + "\n")

    pull.run("--install-cron")
    assert "already present" in pull.run("--install-cron")

    original, line = cron_table.read_text().splitlines()
    assert original == existing
    assert line.startswith("30 9 * * * ")
    assert f"timeout 300 bash {pull.script} # dream-pull" in line
    assert len(list(pull.state.glob("crontab-backup-*.txt"))) == 1


def test_install_cron_aborts_on_listing_error(pull, cron_table):
    original = b"0 7 * * * other-job\n"
    cron_table.write_bytes(original)
    pull.env["CRON_READ_ERROR"] = "cannot open spool"

    assert "cannot open spool" in pull.run("--install-cron", status=1)
    assert cron_table.read_bytes() == original
    assert not list(pull.state.glob("crontab-backup-*.txt"))


def test_install_cron_backs_up_original_with_private_permissions(pull, cron_table):
    original = b"# old jobs\n0 7 * * * other-job\n\n"
    cron_table.write_bytes(original)

    pull.run("--install-cron")

    (backup,) = pull.state.glob("crontab-backup-*.txt")
    assert backup.read_bytes() == original
    assert backup.stat().st_mode & 0o777 == 0o600


def test_install_cron_restores_original_when_write_drops_a_line(pull, cron_table):
    original = b"0 7 * * * other-job\n0 8 * * * second-job\n"
    cron_table.write_bytes(original)
    pull.env["CRON_DROP_LINE"] = "1"

    assert "restored" in pull.run("--install-cron", status=1)
    assert cron_table.read_bytes() == original


def test_install_cron_creates_table_when_none_exists(pull, cron_table):
    pull.run("--install-cron")

    (line,) = cron_table.read_text().splitlines()
    assert line.endswith("# dream-pull")
    (backup,) = pull.state.glob("crontab-backup-*.txt")
    assert backup.read_bytes() == b""


def test_install_cron_reports_failed_restore(pull, cron_table):
    original = b"0 7 * * * other-job\n"
    cron_table.write_bytes(original)
    pull.env["CRON_DROP_LINE"] = "1"
    pull.env["CRON_FAIL_RESTORE"] = "1"

    error = pull.run("--install-cron", status=2)

    (backup,) = pull.state.glob("crontab-backup-*.txt")
    assert "crontab restore failed" in error
    assert "cannot restore spool" in error
    assert str(backup) in error
    assert backup.read_bytes() == original


def test_busy_log_lock_exits_successfully(pull):
    pull.state.mkdir()
    with pull.log.open("a") as log:
        fcntl.flock(log, fcntl.LOCK_EX)
        pull.run()
    assert "lock held" in pull.log.read_text()
    assert not pull.alerts.exists()


def test_directory_cap_refuses_entire_directory(pull):
    (pull.dreams / DREAM).write_text("dream")
    (pull.held / HELD).write_text("held")
    for index in range(5000):
        (pull.held / str(index)).touch()
    pull.run()
    assert not pull.pending.exists()
    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(1)]
    assert "5000" in pull.log.read_text()


def test_a_year_of_old_notes_does_not_stop_the_pull(pull):
    (pull.dreams / DREAM).write_text("dream")
    for index in range(400):
        day = date.today() - timedelta(days=10 + index)
        (pull.dreams / f"dream-{day}.md").write_text("old")
    pull.run()
    assert (pull.out / DREAM).read_text() == "dream"
    assert "skipped 400 old notes" in pull.log.read_text()
    assert not pull.alerts.exists()


def test_alert_is_sent_without_being_spoken(pull):
    alert = pull.home.parent / "voice.sh"
    alert.write_text('echo "$QF_ALERT_VOICE" >> "$ALERT_FILE"\n')
    pull.env["DREAM_PULL_ALERT"] = f'bash "{alert}"'
    pull.env["QF_ALERT_VOICE"] = "1"
    (pull.dreams / DREAM).write_bytes(b"good")
    (pull.held / "unexpected.md").write_bytes(b"x")

    pull.run()

    assert pull.alerts.read_text() == "0\n"


def test_refusals_across_directories_share_one_alert(pull):
    (pull.dreams / DREAM).write_text("dream")
    (pull.dreams / "dream-secret").touch()
    (pull.held / "held-secret").touch()
    pull.run()
    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(2)]
    assert all(name in pull.log.read_text() for name in ("dream-secret", "held-secret"))


@pytest.mark.parametrize("kind", ["count", "bytes"])
def test_run_budget_counts_destination_writes(pull, kind):
    if kind == "count":
        pull.env["DREAM_PULL_MAX_FILES"] = "2"
        body = b"dream"
    else:
        pull.env["DREAM_PULL_MAX_BYTES"] = str(5 * 1024 * 1024)
        body = b"x" * (4 * 1024 * 1024)
    (pull.dreams / DREAM).write_bytes(body)
    (pull.held / HELD).write_text("held")
    pull.run()
    assert (pull.out / DREAM).read_bytes() == body
    assert (pull.memory / DREAM).read_bytes() == body
    assert not (pull.pending / HELD).exists()
    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(1)]

    pull.run()
    assert (pull.pending / HELD).read_text() == "held"
    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(1)]


@pytest.mark.parametrize(
    "name",
    [
        "dream-2025-02-29.md",
        "held-2025-02-29T0000.md",
        "held-{today}T2460.md",
        "dream-{tomorrow}.md",
        "held-{tomorrow}T0000.md",
    ],
)
def test_invalid_or_future_name(pull, name):
    name = dated(name)
    (pull.dreams / DREAM).write_text("dream")
    directory, destination = (pull.dreams, pull.out) if name.startswith("dream") else (
        pull.held, pull.pending
    )
    (directory / name).write_text("refuse")
    pull.run()
    assert not (destination / name).exists()
    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(1)]


def test_old_notes_share_one_log_note(pull):
    (pull.dreams / DREAM).write_text("fresh")
    old = TODAY - timedelta(days=4)
    (pull.dreams / f"dream-{old}.md").touch()
    (pull.dreams / f"dream-{old - timedelta(days=1)}.md").touch()
    (pull.held / f"held-{old}T2359.md").touch()

    pull.run()

    assert not pull.alerts.exists()
    assert pull.log.read_text().split(" | ")[1:] == ["skipped 3 old notes\n"]
    for directory in (pull.out, pull.memory):
        assert list(directory.iterdir()) == [directory / DREAM]
        assert (directory / DREAM).read_text() == "fresh"
    assert not pull.pending.exists()


def test_old_note_does_not_count_toward_symlink_alert(pull):
    (pull.dreams / DREAM).write_text("fresh")
    (pull.dreams / f"dream-{TODAY - timedelta(days=4)}.md").touch()
    (pull.held / HELD).symlink_to(pull.dreams / DREAM)

    pull.run()

    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(1)]
    assert f"refused {HELD!r}: expected a regular file" in pull.log.read_text()


@pytest.mark.parametrize("kind", ["hardlink", "future mtime", "invalid UTF-8", "NUL"])
def test_reject_unsafe_source_file(pull, kind):
    (pull.dreams / DREAM).write_text("dream")
    source = pull.held / HELD
    source.write_bytes({"invalid UTF-8": b"\xff", "NUL": b"a\0b"}.get(kind, b"held"))
    if kind == "hardlink":
        os.link(source, pull.root / "other-link")
    if kind == "future mtime":
        future = time.time() + 600
        os.utime(source, (future, future))
    pull.run()
    assert not (pull.pending / HELD).exists()
    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(1)]


def test_different_old_destination_is_immutable(pull):
    (pull.dreams / DREAM).write_text("new")
    pull.out.mkdir(parents=True)
    pull.memory.mkdir(parents=True)
    for path, body in [(pull.out / DREAM, "old"), (pull.memory / DREAM, "new")]:
        path.write_text(body)
        old = time.time() - 3 * 86400
        os.utime(path, (old, old))
    pull.run()
    assert (pull.out / DREAM).read_text() == "old"
    assert not pull.last_run.exists()
    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(1)]
    assert DREAM in pull.log.read_text()


def run_inline(pull, monkeypatch):
    """Run the embedded Python for failures that need injected system calls."""
    code = pull.script.read_text().split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    monkeypatch.setattr("sys.argv", ["-", str(pull.root)])
    for key, value in pull.env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit) as result:
        exec(compile(code, str(pull.script), "exec"), {})
    return result.value.code


@pytest.mark.parametrize("kind", ["directory owner", "file owner", "mount"])
def test_reject_untrusted_source_metadata(pull, monkeypatch, kind):
    from types import SimpleNamespace

    (pull.dreams / DREAM).write_text("dream")
    source = pull.held / HELD
    source.write_text("held")
    path = source if kind == "file owner" else pull.held
    original = os.fstat

    def fstat(fd):
        info = original(fd)
        if os.readlink(f"/proc/self/fd/{fd}") != str(path):
            return info
        fields = {field: getattr(info, field) for field in dir(info) if field.startswith("st_")}
        fields["st_dev" if kind == "mount" else "st_uid"] += 1
        return SimpleNamespace(**fields)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", fstat)
        assert run_inline(pull, patch) == 0
    assert not pull.pending.exists()
    assert pull.alerts.read_text().splitlines() == [REFUSAL.format(1)]


def test_missing_default_source_user_fails_closed(pull, monkeypatch):
    import pwd

    def missing(name):
        assert name == "uj-notify"
        raise KeyError(name)

    (pull.dreams / DREAM).write_text("dream")
    del pull.env["DREAM_PULL_SRC_UID"]
    monkeypatch.delenv("DREAM_PULL_SRC_UID", raising=False)
    monkeypatch.setattr(pwd, "getpwnam", missing)
    assert run_inline(pull, monkeypatch) == 1
    assert not pull.out.exists()
    assert pull.alerts.read_text().splitlines() == [
        "dream-pull: cannot determine source UID; see state/dream-pull.log"
    ]


def test_alert_has_timeout_and_logs_timeout_failure(pull, monkeypatch):
    (pull.dreams / DREAM).write_text("dream")
    (pull.held / "unexpected").touch()
    calls = []

    def time_out(argv, *, timeout, **kwargs):
        calls.append((argv[-1], timeout))
        raise subprocess.TimeoutExpired(argv, timeout)

    monkeypatch.setattr(subprocess, "run", time_out)
    assert run_inline(pull, monkeypatch) == 0
    assert calls == [(REFUSAL.format(1), 30)]
    assert "alert failed" in pull.log.read_text()


def test_search_only_ancestors_still_pull(pull):
    # f6 run 1: bill has only --x on /var/lib/uj-notify and its state/, r-x on the outbox.
    (pull.dreams / DREAM).write_text("dream")
    (pull.held / HELD).write_text("held")
    source = pull.dreams.parents[1]
    ancestors = [source, source / ".claude", source / "state"]
    for path in ancestors:
        path.chmod(0o111)
    try:
        pull.run()
    finally:
        for path in ancestors:
            path.chmod(0o755)
    assert (pull.out / DREAM).read_text() == "dream"
    assert (pull.pending / HELD).read_text() == "held"
    assert "copied=3" in pull.log.read_text()
    assert not pull.alerts.exists()


@pytest.mark.parametrize("link", ["ancestor", "source"])
def test_symlinked_source_path_is_refused(pull, link):
    (pull.dreams / DREAM).write_text("dream")
    moved = pull.dreams.parent if link == "ancestor" else pull.dreams
    real = pull.root / "elsewhere"
    moved.rename(real)
    moved.symlink_to(real)
    pull.run(status=1)
    assert not (pull.out / DREAM).exists()
    assert "refused source directory" in pull.log.read_text()
