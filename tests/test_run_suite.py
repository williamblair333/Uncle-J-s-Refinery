"""scripts/run_suite.py: no test file is left out, and a failure can't pass as green."""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("run_suite", ROOT / "scripts/run_suite.py")
rs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rs)
GOOD, BAD = "def test_x(): pass", "def test_y(): assert 'the reason' == ''"


def suite(folder, *args):
    return subprocess.run([sys.executable, str(ROOT / "scripts/run_suite.py"), *args, "."],
                          cwd=folder, capture_output=True, text=True, timeout=60)


def write(folder, **files):
    folder.mkdir(exist_ok=True)
    for name, body in files.items():
        (folder / f"{name}.py").write_text(body)


def test_every_file_is_in_exactly_one_group():
    files = sorted((ROOT / "tests").rglob("test_*.py"))
    grouped = [f for g in rs.groups(files) for f in g]
    assert sorted(grouped) == files and len(files) > 300


def test_all_files_pytest_finds_run_and_no_others(tmp_path):
    write(tmp_path, test_a=GOOD, b_test=GOOD, helper=BAD, test_empty="")
    write(tmp_path / "sub", test_c=GOOD)
    write(tmp_path / ".hidden", test_d=BAD)
    (tmp_path / "test_dangling.py").symlink_to("/nonexistent")
    done = suite(tmp_path)
    assert done.returncode == 0, done.stdout
    assert "3 tests in 3 files, 0 groups failed" in done.stdout and "3 passed" in done.stdout


def test_a_failure_is_shown_last_and_fails_the_run(tmp_path):
    write(tmp_path, **{f"test_ok{i}": GOOD for i in range(8)}, test_bad=BAD + "\n# the biggest file" * 50)
    done = suite(tmp_path, "-j", "2")
    assert done.returncode == 1
    shown = done.stdout
    assert shown.index("== FAILED") > shown.rindex("-- ") and "the reason" in shown.split("== FAILED")[1]


def test_what_pytest_finds_by_its_settings_or_a_link_runs_too(tmp_path):
    write(tmp_path / "elsewhere", test_linked=BAD)
    here = tmp_path / "here"
    write(here, test_ok=GOOD)
    (here / "linked").symlink_to(tmp_path / "elsewhere")
    assert suite(here).returncode == 1
    (here / "linked").unlink()
    assert suite(here).returncode == 0
    write(here, check_this=BAD)
    (here / "pytest.ini").write_text("[pytest]\npython_files = test_*.py check_*.py\n")
    assert suite(here).returncode == 1


def test_a_process_that_dies_or_a_file_that_cannot_load_fails_the_run(tmp_path):
    write(tmp_path, test_ok=GOOD, test_dies="import os\ndef test_z(): os._exit(9)")
    assert suite(tmp_path).returncode == 1
    write(tmp_path, test_dies="import no_such_module")
    assert suite(tmp_path).returncode == 1


def test_no_tests_at_all_is_a_failure(tmp_path):
    assert suite(tmp_path).returncode == 1
    write(tmp_path, test_typo="def tets_x(): assert 0")
    assert suite(tmp_path).returncode == 1
