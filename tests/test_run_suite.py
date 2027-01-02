"""scripts/run_suite.py: no test file is left out, and a failure can't pass as green."""
import importlib.util
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("run_suite", ROOT / "scripts/run_suite.py")
rs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rs)
GOOD, BAD = "def test_x(): pass", "def test_y(): assert 'the reason' == ''"


def start(folder, *args):
    (folder / ".tmp").mkdir(exist_ok=True)
    return subprocess.Popen([sys.executable, str(ROOT / "scripts/run_suite.py"), *args, "."], cwd=folder, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={**os.environ, "TMPDIR": f"{folder}/.tmp"})


def suite(folder, *args):
    with start(folder, *args) as proc:
        out, err = proc.communicate(timeout=60)
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


def folders(folder):
    """What the runner left in its temp folder: the parts' folders."""
    return sorted(str(p.relative_to(folder / ".tmp")).split("/", 1)[1] for p in (folder / ".tmp").glob("pytest-rs*/*"))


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


def test_each_process_has_its_own_temp_folder_gone_when_it_passed(tmp_path):
    """Sharing one, a pytest that ended could unlock and delete the folder of one still running (#1129, 2027-01-02)."""
    note = "def test_x(tmp_path):\n    with open('roots', 'a') as f: print(tmp_path.parents[2], file=f)"
    write(tmp_path, **{f"test_{i}": note for i in range(rs.GROUP + 1)})
    done = suite(tmp_path)
    roots = (tmp_path / "roots").read_text().split()
    assert done.returncode == 0 and len(roots) == rs.GROUP + 1, done.stdout
    assert len(set(roots)) == 2 and not list((tmp_path / ".tmp").glob("pytest-rs*")), roots


@pytest.mark.parametrize("end", ["assert 0", "import os; os.kill(os.getpid(), 9)"], ids=["failed", "killed"])
def test_only_the_failed_parts_folder_stays_until_the_next_run(tmp_path, end):
    keep = "def test_x(tmp_path):\n    (tmp_path / 'why').write_text('this')\n    "
    write(tmp_path, **{f"test_{i}": GOOD for i in range(rs.GROUP)}, test_bad=keep + end + "\n# the biggest file" * 50)
    write(tmp_path, test_2=keep + "pass" + "\n# second biggest: the other part" * 20)
    done = suite(tmp_path)
    assert done.returncode == 1 and folders(tmp_path) == ["0"], done.stdout
    kept = Path(done.stdout.split("until the next run: ")[1].split()[0])
    assert [p.read_text() for p in kept.rglob("why") if "current" not in str(p)] == ["this"]
    write(tmp_path, test_bad=GOOD)
    assert suite(tmp_path).returncode == 0 and not kept.exists() and not folders(tmp_path)


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM])
def test_a_stopped_run_ends_its_parts_and_leaves_no_folder(tmp_path, stop):
    slow = "import os, time\ndef test_x(tmp_path):\n    open(f'on-{os.getpid()}', 'w').close(); time.sleep(50)"
    write(tmp_path, **{f"test_{i}": slow for i in range(3 * rs.GROUP)})
    proc = start(tmp_path, "-j", "2")
    until = time.monotonic() + 30
    while len(on := list(tmp_path.glob("on-*"))) < 2 and time.monotonic() < until:
        time.sleep(0.05)
    proc.send_signal(stop)
    out = proc.communicate(timeout=25)[0]
    assert proc.returncode == 130 and "stopped before the end" in out, out
    assert len(on) == 2 and len(list(tmp_path.glob("on-*"))) == 2       # no part that was waiting has started
    assert not any(Path(f"/proc/{p.name[3:]}").exists() for p in on) and not list((tmp_path / ".tmp").glob("pytest-rs*"))
