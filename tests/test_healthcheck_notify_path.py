"""scripts/healthcheck-notify.sh: it finds what the health check needs, and a failure always reaches William."""
import os
import pathlib
import shutil
import signal
import subprocess
import time

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "healthcheck-notify.sh"


def notify(tmp_path, healthcheck, **env):
    """Run it on a health check made here. Returns the Telegram message, or None when none was sent."""
    root = tmp_path / "root"
    (root / "scripts").mkdir(parents=True)
    (root / "lib").mkdir()
    shutil.copy(SCRIPT, root / "scripts")
    (root / ".env").write_text("TELEGRAM_BOT_TOKEN=x\nTELEGRAM_CHAT_ID=y\n")
    (root / "lib" / "notify.sh").write_text(f'notify_send_text() {{ printf "%s" "$1" > "{tmp_path}/sent"; }}\n')
    (root / "healthcheck.sh").write_text(healthcheck)
    result = subprocess.run(
        ["bash", str(root / "scripts" / "healthcheck-notify.sh")],
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", **env},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    sent = tmp_path / "sent"
    return sent.read_text() if sent.exists() else None


def test_healthcheck_finds_tools_in_local_bin_under_cron_path(tmp_path):
    """cron's PATH lacks ~/.local/bin, where claude lives."""
    local_bin = tmp_path / ".local" / "bin"
    local_bin.mkdir(parents=True)
    claude = local_bin / "claude"
    claude.write_text("#!/bin/sh\n")
    claude.chmod(0o755)
    assert notify(tmp_path, f'command -v claude > "{tmp_path}/found"\nexit 0\n') is None
    assert (tmp_path / "found").read_text().strip() == str(claude)


def test_a_failure_line_cannot_break_the_html_message(tmp_path):
    sent = notify(tmp_path, 'echo "    X   index <unknown> & 3 > 2"\necho "HEALTHCHECK: fail (1)"\nexit 1\n')
    assert "• index &lt;unknown&gt; &amp; 3 &gt; 2" in sent
    assert "<b>Health check failed</b> (1 issue(s))" in sent


def test_a_health_check_that_hangs_is_reported(tmp_path):
    sent = notify(tmp_path, 'echo "Docker:"\nsleep 300\n', QF_HEALTHCHECK_LIMIT="1")
    assert "didn't finish within 1 seconds; its last line: Docker:" in sent


@pytest.fixture
def stubborn(tmp_path):
    """A health check whose child ignores the stop signal and keeps the output open. The child is killed afterwards."""
    pid = tmp_path / "pid"
    yield f"""echo "Docker:"
bash -c 'trap "" TERM; echo $$ > "{pid}"; exec sleep 120'
"""
    os.kill(int(pid.read_text()), signal.SIGKILL)


def test_a_program_that_ignores_the_stop_signal_cannot_hold_up_the_alert(tmp_path, stubborn):
    temp = tmp_path / "temp"
    temp.mkdir()
    sent = notify(tmp_path, stubborn, QF_HEALTHCHECK_LIMIT="1", TMPDIR=str(temp))
    assert "didn't finish within 1 seconds; its last line: Docker:" in sent
    assert not list(temp.iterdir())


def test_the_output_file_is_removed_when_the_alert_job_is_stopped(tmp_path):
    temp = tmp_path / "temp"
    temp.mkdir()
    # The health check stops the job that started it: its parent is timeout, and timeout's parent is the script.
    with pytest.raises(AssertionError):
        notify(tmp_path, f'ls "{temp}" > "{tmp_path}/seen"\nkill -TERM "$(cut -d" " -f4 /proc/$PPID/stat)"\n',
               TMPDIR=str(temp))
    assert (tmp_path / "seen").read_text().strip()
    deadline = time.monotonic() + 5
    while list(temp.iterdir()) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not list(temp.iterdir())
