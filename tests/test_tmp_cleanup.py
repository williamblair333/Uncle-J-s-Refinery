"""tests/conftest.py and the pytest settings leave no files behind after a passing run (q179)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INNER = """
def test_sealed(tmp_path):
    deep = tmp_path / "a/b"
    deep.mkdir(parents=True)
    (deep / "f").write_text("x")
    deep.chmod(0o500)
    deep.parent.chmod(0o000)

def test_other(tmp_path):
    (tmp_path / "kept").touch()
    assert {ok}
"""


def _inner(tmp_path, ok):
    """Run two tests under this repo's conftest and settings; return what is left in their temp folder."""
    project, temp = tmp_path / "project", tmp_path / "temp"
    (project / "tests").mkdir(parents=True)
    temp.mkdir()
    shutil.copy(REPO / "pyproject.toml", project)
    shutil.copy(REPO / "tests/conftest.py", project / "tests")
    (project / "tests/test_inner.py").write_text(INNER.format(ok=ok))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"], cwd=project,
                         env={**env, "TMPDIR": str(temp)}, capture_output=True, text=True, timeout=60)
    assert run.returncode == (0 if ok else 1), run.stdout + run.stderr
    return sorted(p.name for p in temp.rglob("*") if not p.is_dir() and not p.is_symlink()), temp


def test_a_passing_run_leaves_no_files(tmp_path):
    files, temp = _inner(tmp_path, True)
    assert files == []
    assert not list(temp.glob("refinery-test-crontab-guard-*"))
    assert not list(temp.rglob("test_sealed*")) and not list(temp.rglob("agy-logs*"))


def test_a_failed_test_keeps_its_folder(tmp_path):
    files, temp = _inner(tmp_path, False)
    assert files == ["kept"]
    assert not list(temp.rglob("test_sealed*")) and not list(temp.rglob("agy-logs*"))
