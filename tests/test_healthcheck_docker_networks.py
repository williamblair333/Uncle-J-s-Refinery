"""healthcheck.sh's check_docker_networks: warn before Docker runs out of address ranges (CI broke on 2026-11-29)."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_STUBS = ('step() { :; }\nok() { echo "OK $*"; }\nwarn() { echo "WARN $*"; }\n'
          'na() { echo "NA $*"; }\nhint() { echo "HINT $*"; }\n')
_POOL = [f"172.{n}.0.0/16" for n in range(17, 32)] + [f"192.168.{n}.0/20" for n in range(0, 256, 16)]


def _run(tmp_path, rows, pools="null", inspect_rc=0, installed=True):
    hc = (_REPO / "healthcheck.sh").read_text(encoding="utf-8")
    func = re.search(r"^check_docker_networks\(\) {\n.*?^}\n", hc, re.S | re.M).group(0)
    (tmp_path / "rows").write_text("".join(f"{r}\n" for r in rows))
    (tmp_path / "docker").write_text(f"""#!/bin/bash
case "$1 $2" in
    "info --format") echo '{pools}' ;;
    "network ls") echo id1 ;;
    "network inspect") cat '{tmp_path}/rows'; exit {inspect_rc} ;;
    *) echo "$*" >> '{tmp_path}/unexpected' ;;
esac
""")
    (tmp_path / "docker").chmod(0o755)
    if not installed:
        (tmp_path / "docker").unlink()
    path = f"{tmp_path}:{os.environ['PATH']}" if installed else str(tmp_path)
    out = subprocess.run([shutil.which("bash"), "-c", f"set -uo pipefail\n{_STUBS}{func}\ncheck_docker_networks"], text=True,
                         capture_output=True, check=True, timeout=20,
                         env={**os.environ, "PATH": path}).stdout.splitlines()
    assert not (tmp_path / "unexpected").exists(), "the check ran a docker command that isn't a read"
    return out


def _nets(count, ci_idle=0, ci_busy=0):
    names = [("GITEA-ACTIONS-TASK-7-network", 0)] * ci_idle + [("GITEA-ACTIONS-TASK-8-network", 1)] * ci_busy
    names += [("app_default", 0)] * (count - len(names))
    return [f"{name} {held} {net} " for (name, held), net in zip(names, _POOL)]


def test_all_31_built_in_ranges_are_counted(tmp_path):
    assert _run(tmp_path, _nets(31))[0].startswith("WARN Docker has 0 of 31 ")


@pytest.mark.parametrize("count,word", [(21, "OK "), (22, "WARN ")])
def test_warns_when_fewer_than_ten_are_left(tmp_path, count, word):
    assert _run(tmp_path, _nets(count))[0].startswith(word)


def test_networks_outside_the_built_in_ranges_do_not_count(tmp_path):
    own = ["lab 0 10.9.0.0/24 ", "lab2 0 172.16.5.0/24 ", "lab3 0 172.32.0.0/16 ", "bare 0 "]
    assert _run(tmp_path, _nets(21) + own) == ["OK 21 of 31 address ranges used"]


def test_only_ci_networks_without_a_container_are_called_leftovers(tmp_path):
    hinted = _run(tmp_path, _nets(25, ci_idle=7, ci_busy=2))[1]
    assert hinted.startswith("HINT 7 are leftovers of finished CI jobs. With no CI job running:")
    other = _run(tmp_path, _nets(25, ci_busy=2))[1]
    assert "leftovers" not in other
    assert "dangling" not in hinted + other, "Docker 26.1's dangling filter also lists networks in use"


@pytest.mark.parametrize("kw", [{"pools": '[{"Base":"10.0.0.0/8","Size":24}]'}, {"inspect_rc": 1}])
def test_own_pools_or_no_answer_give_no_verdict(tmp_path, kw):
    assert [line[:3] for line in _run(tmp_path, _nets(31), **kw)] == ["NA "]


def test_a_machine_without_docker_says_so(tmp_path):
    assert _run(tmp_path, [], installed=False) == ["NA Docker isn't installed here"]


def test_the_check_is_called():
    assert re.search(r"^check_docker_networks$", (_REPO / "healthcheck.sh").read_text(encoding="utf-8"), re.M)
