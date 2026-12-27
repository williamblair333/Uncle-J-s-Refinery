"""healthcheck.sh's check_kwin_bell: a desktop bell that was turned off and is on again gets a warning."""
import os
import re
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_STUBS = ('step() { :; }\nok() { echo "OK $*"; }\nwarn() { echo "WARN $*"; }\n'
          'na() { echo "NA $*"; }\nhint() { echo "HINT $*"; }\n')
OFF = "[Compositing]\nEnabled=true\n\n[Plugins]\nblurEnabled=true\nsystembellEnabled=false\n\n[Tiling]\npadding=4\n"


def _run(tmp_path, kwinrc, running="kwin_x11"):
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "pgrep").write_text(f"#!/bin/bash\n[[ {running} =~ ^(${{@: -1}})$ ]]\n")
    (tmp_path / "pgrep").chmod(0o755)
    (tmp_path / "kwinrc").unlink(missing_ok=True)
    if kwinrc is not None:
        (tmp_path / "kwinrc").write_text(kwinrc)
    hc = (_REPO / "healthcheck.sh").read_text(encoding="utf-8")
    assert re.search(r"^check_kwin_bell$", hc, re.M), "defined but never called"
    func = re.search(r"^check_kwin_bell\(\) {\n.*?^}\n", hc, re.S | re.M).group(0)
    return subprocess.run(["bash", "-c", f"set -euo pipefail\n{_STUBS}{func}\ncheck_kwin_bell"], text=True,
                          capture_output=True, check=True, timeout=10,
                          env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "REPO_ROOT": str(tmp_path),
                               "XDG_CONFIG_HOME": str(tmp_path)}).stdout.splitlines()


@pytest.mark.parametrize("later", [
    None,
    "[Plugins]\nblurEnabled=true\n",
    OFF.replace("=false", "=true"),
    "[Other]\nsystembellEnabled=false\n",
])
def test_a_bell_that_was_off_and_is_on_again_warns(tmp_path, later):
    assert [line.split()[0] for line in _run(tmp_path, OFF)] == ["OK"]
    out = _run(tmp_path, later)
    assert out[0].startswith("WARN the desktop bell is on again")
    assert "systembellEnabled false" in out[1]


@pytest.mark.parametrize("old,new", [
    ("bellEnabled=", "bellEnabled[$i]="), ("[Plugins]", "[Plugins][$i]"), ("=false", " = false"),
    ("=false", "=False"), ("\n", "\r\n"),
])
def test_every_way_kde_writes_off_counts_as_off(tmp_path, old, new):
    assert old in OFF
    assert [line.split()[0] for line in _run(tmp_path, OFF.replace(old, new))] == ["OK"]


def test_a_wayland_session_is_checked_too(tmp_path):
    _run(tmp_path, OFF, running="kwin_wayland")
    assert _run(tmp_path, None, running="kwin_wayland")[0].startswith("WARN ")


def test_a_bell_nobody_turned_off_is_left_alone(tmp_path):
    for _ in range(2):
        assert [line.split()[0] for line in _run(tmp_path, None)] == ["NA"]


def test_silent_without_kwin(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state/kwin-bell-off").touch()
    assert _run(tmp_path, None, running="kwin") == []


def test_a_setting_that_cannot_be_recorded_says_so(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state").chmod(0o500)
    if os.access(tmp_path / "state", os.W_OK):
        pytest.skip("runs as root: every folder is writable")
    out = _run(tmp_path, OFF)
    assert out[0].startswith("OK ") and out[1].startswith("HINT couldn't write")
