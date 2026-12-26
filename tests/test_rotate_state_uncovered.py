"""rotate_state.py --uncovered: big files and folders in the state folders that no rule or exemption covers."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/rotate_state.py"
sys.path.insert(0, str(SCRIPT.parent))
import rotate_state  # noqa: E402

MB = 1024**2


@pytest.fixture
def box(tmp_path):
    class Box:
        root, home = tmp_path / "repo", tmp_path / "home"
        config = tmp_path / "rules.txt"

        def big(self, name, size=2 * MB):
            path = self.home / name[2:] if name.startswith("~/") else self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as out:
                out.truncate(size)
            return path

        def report(self, rules=""):
            self.config.write_text(rules)
            env = {**os.environ, "QF_ROT_ROOT": str(self.root), "QF_ROT_HOME": str(self.home),
                   "QF_ROT_CONFIG": str(self.config)}
            return subprocess.run([sys.executable, str(SCRIPT), "--uncovered"], capture_output=True, text=True,
                                  env=env, timeout=30)

        def names(self, rules=""):
            result = self.report(rules)
            assert result.returncode == 0, result.stderr
            return [line.split(" MB ", 1)[1].removeprefix(f"{self.root}/").replace(f"{self.home}/", "~/")
                    for line in result.stdout.splitlines()]

    (tmp_path / "repo/state").mkdir(parents=True)
    return Box()


def test_a_big_log_whose_name_the_code_never_spells_out_is_listed_with_its_size(box):
    box.big("state/run-20261226-a1b2.log", 3 * MB)
    assert box.report().stdout == f"3.0 MB {box.root}/state/run-20261226-a1b2.log\n"


def test_both_state_folders_and_their_subfolders_are_searched(box):
    box.big("~/.claude/state/feed.jsonl", 3 * MB)
    box.big("state/deep/er/trace.bin")
    assert box.names() == ["~/.claude/state/feed.jsonl", "state/deep/er/trace.bin"]


def test_a_file_of_one_megabyte_is_not_big(box):
    box.big("state/edge.log", MB)
    assert box.names() == []


@pytest.mark.parametrize("rule,name", [
    ("file state/a.log 9M 3", "state/a.log"),
    ("file state/a.log 9M 3", "state/a.log.20261206.gz"),
    ("file state/a.log 9M 3", "state/a.log.20261206-101500.gz"),
    ("jsonl state/a.jsonl 9M 3", "state/a.jsonl.rotating"),
    ("file state/a-*.log 9M 3", "state/a-1.log"),
    ("dir state/runs 30d -", "state/runs/any.bin"),
    ("file ~/.claude/state/a.log 9M 3", "~/.claude/state/a.log"),
    ("# exempt state/a.log: kept on purpose", "state/a.log"),
    ("# exempt state/a.log: kept on purpose", "state/a.log.20261022"),
    ("# exempt state/pack/: rebuilt weekly", "state/pack/deep/a.whl"),
    ("# exempt state/export*/: made by hand", "state/export2/a.jsonl"),
])
def test_a_rule_or_an_exemption_covers_it(box, rule, name):
    box.big(name)
    assert box.names() == [name]
    assert box.names(rule) == []


@pytest.mark.parametrize("rule,name", [
    ("file state/a.log 9M 3", "state/a.log.bak"),
    ("file state/a.log 9M 3", "state/a.logs"),
    ("file state/*.log 9M 3", "state/deep/a.log"),
    ("dir state/runs 30d -", "state/runs/deep/a.bin"),
    ("file state/a.log", "state/a.log"),
    ("# exempt state/a.log:", "state/a.log"),
    ("# exempt state/a.log: kept on purpose", "state/a.logs"),
    ("# exempt state/pack: a file, not a folder", "state/pack/a.whl"),
])
def test_what_a_rule_does_not_reach_is_still_listed(box, rule, name):
    box.big(name)
    assert box.names(rule) == [name]


def test_many_small_files_add_up_to_a_folder(box, monkeypatch):
    monkeypatch.setattr(rotate_state, "BIG_FOLDER", 5 * MB)
    for number in range(6):
        box.big(f"state/backups/{number}/copy", MB)
        box.big(f"state/top-{number}", MB)
    box.config.write_text("")
    found, errors = rotate_state.uncovered(box.root, box.home, box.config)
    assert (found, errors) == ([(6 * MB, f"{box.root}/state/backups/")], [])


def test_a_link_is_not_followed(box):
    outside = box.big("elsewhere/big.log")
    (box.root / "state/link.log").symlink_to(outside)
    (box.root / "state/linked").symlink_to(outside.parent)
    assert box.names() == []


def test_a_file_that_vanishes_during_the_walk_is_skipped(box, monkeypatch):
    gone, real = box.big("state/gone.log"), os.lstat
    box.config.write_text("")

    def lstat(path, *args, **kwargs):
        if str(path) == str(gone):
            raise FileNotFoundError(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(rotate_state.os, "lstat", lstat)
    assert rotate_state.uncovered(box.root, box.home, box.config) == ([], [])


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
def test_a_folder_it_cannot_read_is_an_error_not_a_clean_answer(box):
    locked = box.big("state/locked/a.log").parent
    locked.chmod(0)
    try:
        result = box.report()
    finally:
        locked.chmod(0o755)
    assert result.returncode == 1 and "locked" in result.stderr


def test_a_name_with_control_characters_is_printed_escaped(box):
    box.big("state/a\x1b[31m.log")
    out = box.report().stdout
    assert "\x1b" not in out and "x1b[31m" in out


def test_it_changes_nothing_even_when_a_file_is_over_its_limit(box):
    box.big("state/a.log")
    before = sorted(box.root.rglob("*"))
    assert box.names("file state/a.log 1K 3") == []
    assert sorted(box.root.rglob("*")) == before and (box.root / "state/a.log").stat().st_size == 2 * MB


def test_the_nightly_off_switch_does_not_silence_the_report(box):
    (box.root / "state/disabled-features").write_text("qf-state-rotation\n")
    box.big("state/new.log")
    assert box.names() == ["state/new.log"]


def test_the_real_exemptions_are_not_so_wide_that_a_new_log_is_missed(box):
    box.big("state/brand-new.log")
    box.big("state/new-folder/brand-new.jsonl")
    box.big("~/.claude/state/brand-new.jsonl")
    assert len(box.names((REPO / "config/state-rotation.txt").read_text())) == 3
