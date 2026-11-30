"""Exercise the scratch cleaner and maintenance cron without touching the live cache."""
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AGY_SCRATCH_DAYS", raising=False)
    return tmp_path / ".cache" / "agy-scratch"


def clean(*args):
    return subprocess.run(
        [sys.executable, str(REPO / "scripts/agy-scratch-clean.py"), *args],
        capture_output=True, text=True, check=True,
    )


def old_file(path, days=20):
    path.write_bytes(b"old")
    mtime = time.time() - days * 86400
    os.utime(path, (mtime, mtime))
    return path


def test_old_file_removed_and_new_kept(scratch):
    scratch.mkdir(parents=True)
    old = old_file(scratch / "old")
    new = scratch / "new"
    new.touch()
    assert clean().stdout == "1 files removed, 3 bytes freed, 0 folders removed\n"
    assert not old.exists() and new.exists()


def age(path, days=20):
    mtime = time.time() - days * 86400
    os.utime(path, (mtime, mtime))


def test_old_empty_folders_removed_and_root_kept(scratch):
    leaf = scratch / "repo" / "empty"
    leaf.mkdir(parents=True)
    age(leaf)
    age(leaf.parent)
    assert clean().stdout == "0 files removed, 0 bytes freed, 2 folders removed\n"
    assert list(scratch.iterdir()) == []


def test_a_fresh_empty_folder_stays(scratch):
    # The jail creates a job's scratch folder at start; one made just before the run is in use.
    fresh = scratch / "repo-1234abcd"
    fresh.mkdir(parents=True)
    assert clean().stdout == "0 files removed, 0 bytes freed, 0 folders removed\n"
    assert fresh.is_dir()


def test_symlinks_skipped(scratch, tmp_path):
    scratch.mkdir(parents=True)
    outside = old_file(tmp_path / "outside")
    file_link = scratch / "file-link"
    file_link.symlink_to(outside)
    dir_link = scratch / "dir-link"
    dir_link.symlink_to(tmp_path, target_is_directory=True)
    result = clean()
    assert f"Skipping symlink: {file_link}" in result.stderr
    assert f"Skipping symlink: {dir_link}" in result.stderr
    assert file_link.is_symlink() and dir_link.is_symlink() and outside.exists()


def test_symlink_scratch_root_skipped(scratch, tmp_path):
    scratch.parent.mkdir()
    scratch.symlink_to(tmp_path, target_is_directory=True)
    outside = old_file(tmp_path / "outside")
    assert "Skipping symlink" in clean().stderr
    assert outside.exists() and scratch.is_symlink()


def test_missing_root(scratch):
    assert clean().stdout == "0 files removed, 0 bytes freed, 0 folders removed\n"
    assert not scratch.exists()


def test_dry_run_deletes_nothing(scratch):
    folder = scratch / "repo"
    folder.mkdir(parents=True)
    old = old_file(folder / "old")
    age(folder)  # the file write above made the folder fresh
    result = clean("--dry-run")
    assert "Dry run (would remove): 1 files removed, 3 bytes freed, 1 folders removed" in result.stdout
    assert f"Would remove file: {old}" in result.stdout
    assert f"Would remove folder: {folder}" in result.stdout
    assert old.exists()


def test_days_environment_and_cli_override(scratch, monkeypatch):
    scratch.mkdir(parents=True)
    old = old_file(scratch / "old", days=5)
    monkeypatch.setenv("AGY_SCRATCH_DAYS", "3")
    clean("--days", "7")
    assert old.exists()
    clean()
    assert not old.exists()


def test_cron_install_adds_cleanup_once(tmp_path):
    installer = (REPO / "install.sh").read_text()
    start = installer.index("for entry in", installer.index('step "Setting up maintenance cron jobs"'))
    end = installer.index("\ndone", start) + len("\ndone")
    cron_loop = installer[start:end]
    script = """
set -e
source "$1"
STACK_ROOT="$2"
crontab() {
    case "$1" in
        -l) cat "$STACK_ROOT/crontab";;
        -) cat > "$STACK_ROOT/crontab";;
        *) return 1;;
    esac
}
ok() { :; }
"""
    subprocess.run(
        ["bash", "-c", f"{script}\n{cron_loop}\n{cron_loop}", "bash",
         str(REPO / "lib/feature-helpers.sh"), str(tmp_path)],
        check=True,
    )
    lines = (tmp_path / "crontab").read_text().splitlines()
    marker = "# uncle-j-agy-scratch-clean"
    assert lines.count(marker) == 1
    command = (f'45 4 * * * python3 "{tmp_path}/scripts/agy-scratch-clean.py"'
               f' >> "{tmp_path}/state/agy-scratch-clean.log" 2>&1')
    assert lines.count(command) == 1
    assert lines[lines.index(marker) + 1] == command
