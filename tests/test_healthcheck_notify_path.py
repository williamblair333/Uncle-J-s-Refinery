"""scripts/healthcheck-notify.sh: it finds what the health check needs, and a failure always reaches William."""
import pathlib
import shutil
import subprocess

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
