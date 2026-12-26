"""healthcheck.sh's check_state_uncovered: warn about a big state file that no rotation rule covers."""
from pathlib import Path
import re
import subprocess

import pytest

HEALTHCHECK = Path(__file__).resolve().parent.parent / "healthcheck.sh"
STUBS = ('step() { :; }\nok() { echo "OK $*"; }\nwarn() { echo "WARN $*"; }\n'
         'bad() { echo "BAD $*"; }\nhint() { echo "HINT $*"; }\n')


def run(tmp_path, body):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/rotate_state.py").write_text(f"import sys\nassert sys.argv[1:] == ['--uncovered']\n{body}\n")
    func = re.search(r"^check_state_uncovered\(\) {\n.*?^}\n", HEALTHCHECK.read_text(encoding="utf-8"), re.S | re.M)[0]
    script = f"set -euo pipefail\nREPO_ROOT='{tmp_path}'\n{STUBS}{func}\ncheck_state_uncovered"
    return subprocess.run(["bash", "-c", script], text=True, capture_output=True, check=True,
                          timeout=20).stdout.splitlines()


def test_nothing_uncovered_is_ok(tmp_path):
    assert [line[:3] for line in run(tmp_path, "")] == ["OK "]


def test_it_counts_them_names_the_biggest_three_and_says_what_to_do(tmp_path):
    out = run(tmp_path, "for n in range(5): print(f'{9 - n}.0 MB /s/{n}.log')")
    assert out[0].startswith("WARN ") and " 5 big " in out[0]
    assert out[0].endswith("9.0 MB /s/0.log;8.0 MB /s/1.log;7.0 MB /s/2.log")
    assert "config/state-rotation.txt" in out[1] and "--uncovered" in out[1]


@pytest.mark.parametrize("body", ["sys.exit('error: no config')",
                                  "print('2.0 MB /s/a.log', flush=True); sys.exit('error: no config')"])
def test_a_report_that_failed_is_a_warning_with_its_reason(tmp_path, body):
    out = run(tmp_path, body)
    assert out[0].startswith("WARN ") and "failed: error: no config" in out[0]


def test_the_healthcheck_runs_it():
    assert re.search(r"^check_state_uncovered$", HEALTHCHECK.read_text(encoding="utf-8"), re.M)
