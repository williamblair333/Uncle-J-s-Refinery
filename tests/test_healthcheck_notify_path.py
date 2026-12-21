"""scripts/healthcheck-notify.sh: cron's PATH lacks ~/.local/bin, where claude lives."""
import pathlib
import shutil
import subprocess

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "healthcheck-notify.sh"


def test_healthcheck_finds_tools_in_local_bin_under_cron_path(tmp_path):
    root = tmp_path / "root"
    (root / "scripts").mkdir(parents=True)
    (root / "lib").mkdir()
    shutil.copy(SCRIPT, root / "scripts")
    (root / ".env").write_text("TELEGRAM_BOT_TOKEN=x\nTELEGRAM_CHAT_ID=y\n")
    (root / "lib" / "notify.sh").write_text("")
    (root / "healthcheck.sh").write_text(f'command -v claude > "{tmp_path}/found"\nexit 0\n')
    local_bin = tmp_path / ".local" / "bin"
    local_bin.mkdir(parents=True)
    claude = local_bin / "claude"
    claude.write_text("#!/bin/sh\n")
    claude.chmod(0o755)
    result = subprocess.run(
        ["bash", str(root / "scripts" / "healthcheck-notify.sh")],
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "found").read_text().strip() == str(claude)
