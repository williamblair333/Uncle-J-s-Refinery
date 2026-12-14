"""scripts/retire_check.py: the retirement checklist dry run (QF q85). Read-only, no line text printed."""
import hashlib
from pathlib import Path
import subprocess

import pytest

import scripts.retire_check as rc

ROOT = Path(__file__).resolve().parents[1]


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        h.update(str(p.relative_to(root)).encode())
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()


def test_crontab_line_numbers_only_never_text():
    listing = "# old-proj comment\n17 3 * * * cd /opt/x && run TOKEN=s3cret\n5 5 * * * cd /opt/old-proj && go TOKEN=s3cret\n"
    state, detail = rc.check_crontab(["/opt/old-proj"], listing)
    assert state == "TODO" and "lines 3" in detail
    assert "s3cret" not in detail and "go" not in detail
    assert rc.check_crontab(["/opt/old-proj"], "17 3 * * * other\n")[0] == "DONE"


def test_units_mentioning_the_project_are_todo(tmp_path):
    units = tmp_path / "units"
    units.mkdir()
    (units / "old.timer").write_text("[Timer]\nOnCalendar=daily\n")
    (units / "old.service").write_text("[Service]\nExecStart=/opt/old-proj/run.sh --key=s3cret\n")
    (units / "other.service").write_text("[Service]\nExecStart=/bin/true\n")
    state, detail = rc.check_units(["/opt/old-proj"], (str(units),))
    assert state == "TODO" and "old.service" in detail and "other" not in detail
    assert "s3cret" not in detail
    assert rc.check_units(["/opt/old-proj"], (str(tmp_path / "missing"),))[0] == "DONE"


@pytest.mark.parametrize("text, state", [
    (None, "TODO"), ("# Handoff\nwork in progress\n", "TODO"),
    ("# Handoff\n\n## Retired\n2026-12-14: moved to x\n", "DONE"), ("status: retired\n", "DONE"),
])
def test_handoff_needs_a_retired_section(tmp_path, text, state):
    if text is not None:
        (tmp_path / "HANDOFF.md").write_text(text)
    assert rc.check_handoff(tmp_path)[0] == state


def test_memory_note(tmp_path):
    assert rc.check_memory_note("old-proj", str(tmp_path))[0] == "TODO"
    (tmp_path / "retired-old-proj.md").write_text("what, why, where\n")
    assert rc.check_memory_note("old-proj", str(tmp_path))[0] == "DONE"


@pytest.mark.parametrize("reply, state", [
    ((200, {"archived": True}), "DONE"), ((200, {"archived": False}), "TODO"),
    ((404, {}), "UNKNOWN"),
])
def test_repo_archived(tmp_path, reply, state):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin",
                    "https://gitea.example/bill/old-proj.git"], check=True)
    calls = []
    result = rc.check_repo(tmp_path, fetch=lambda base, token, path: calls.append(path) or reply)
    assert result[0] == state and calls == ["/api/v1/repos/bill/old-proj"]


def test_forge_down_is_unknown_not_a_crash(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin",
                    "https://gitea.example/bill/old-proj.git"], check=True)

    def down(*_):
        raise OSError("connection refused")
    assert rc.check_repo(tmp_path, fetch=down)[0] == "UNKNOWN"


def test_main_is_a_dry_run(tmp_path, monkeypatch, capsys):
    project = tmp_path / "old-proj"
    project.mkdir()
    (project / "HANDOFF.md").write_text("# Handoff\n")
    monkeypatch.setattr(rc, "check_crontab", lambda needles: ("DONE", "none"))
    monkeypatch.setattr(rc, "check_units", lambda needles: ("DONE", "none"))
    monkeypatch.setattr(rc, "MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(rc, "check_memory_note", lambda name: ("DONE", "ok"))
    before = tree_digest(project)
    assert rc.main(["--check", "--no-forge", str(project)]) == 1
    out = capsys.readouterr().out
    assert "MANUAL  tokens revoked" in out and "TODO    HANDOFF updated" in out
    assert "1 to do (dry run; nothing was changed)" in out
    assert tree_digest(project) == before


def test_check_flag_is_required(capsys):
    with pytest.raises(SystemExit) as exit_info:
        rc.main(["/tmp"])
    assert exit_info.value.code == 2


def test_just_recipe_runs_check():
    justfile = (ROOT / "justfile").read_text()
    assert "retire *args:" in justfile
    assert "scripts/retire_check.py --check" in justfile
