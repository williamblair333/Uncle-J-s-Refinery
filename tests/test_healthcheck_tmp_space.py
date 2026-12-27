"""healthcheck.sh's check_tmp_space: warn at 80% of /tmp's inodes or bytes and name the largest folders (q179)."""
import os
import re
import subprocess
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_STUBS = ('step() { :; }\nok() { echo "OK $*"; }\nwarn() { echo "WARN $*"; }\n'
          'na() { echo "NA $*"; }\nhint() { echo "HINT $*"; }\n')
_COUNTS = "cat >/dev/null; printf '5\\t/tmp/e\\n900\\t/tmp/a b\\n70\\t/tmp/c\\n8\\t/tmp/d\\n'"


def _run(tmp_path, df, du="exit 99", find="printf '/tmp/e\\0'"):
    hc = (_REPO / "healthcheck.sh").read_text(encoding="utf-8")
    func = re.search(r"^check_tmp_space\(\) {\n.*?^}\n", hc, re.S | re.M).group(0)
    for name, body in (("df", df), ("du", du), ("find", find)):
        (tmp_path / name).write_text(f"#!/bin/bash\n{body}\n")
        (tmp_path / name).chmod(0o755)
    return subprocess.run(["bash", "-c", f"set -uo pipefail\n{_STUBS}{func}\ncheck_tmp_space"], text=True,
                          capture_output=True, check=True, timeout=10,
                          env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}).stdout.splitlines()


def _df(inodes, size, target="/tmp", fstype="ext4", used_gb=0):
    return f"echo Mounted IUse% Use% Type Used; echo {target} {inodes} {size} {fstype} {used_gb * 1024 * 1024}"


@pytest.mark.parametrize("inodes,size", [("79%", "79%"), ("-", "5%")])
def test_below_the_limit_is_ok_and_counts_nothing(tmp_path, inodes, size):
    out = _run(tmp_path, _df(inodes, size), f"touch {tmp_path}/counted")
    assert len(out) == 1 and out[0].startswith("OK ")
    assert not (tmp_path / "counted").exists()


@pytest.mark.parametrize("inodes,size", [("80%", "13%"), ("2%", "80%"), ("-", "95%")])
def test_either_limit_warns_and_names_the_three_largest(tmp_path, inodes, size):
    warned, hinted = _run(tmp_path, _df(inodes, size), _COUNTS)
    assert warned.startswith("WARN /tmp is filling up")
    assert hinted == ("HINT largest folders by file count: /tmp/a b (900 files), /tmp/c (70 files), "
                      "/tmp/d (8 files)")


def test_a_folder_that_vanishes_during_the_listing_is_not_called_unreadable(tmp_path):
    hinted = _run(tmp_path, _df("99%", "1%"), _COUNTS, find="printf '/tmp/e\\0'; exit 1")[1]
    assert hinted.endswith("/tmp/d (8 files)")


def test_an_incomplete_count_says_so(tmp_path):
    assert "can't read" in _run(tmp_path, _df("99%", "1%"), _COUNTS + "; exit 1")[1]
    assert "stopped counting" in _run(tmp_path, _df("99%", "1%"), _COUNTS + "; exec sleep 5")[1]


@pytest.mark.parametrize("df", [_df("99%", "99%", target="/"), "exit 1"])
def test_skipped_when_tmp_is_not_its_own_volume(tmp_path, df):
    assert [line[:3] for line in _run(tmp_path, df)] == ["NA "]


_SIZES = f'case "$*" in *--block-size=1M*) {_COUNTS};; *) exit 9;; esac'


def test_a_tmp_kept_in_memory_warns_early_and_names_the_largest_by_size(tmp_path):
    warned, hinted = _run(tmp_path, _df("51%", "50%", fstype="tmpfs", used_gb=12), _SIZES)
    assert warned.startswith("WARN /tmp holds 12 GB") and "memory" in warned
    assert hinted == "HINT largest folders by size: /tmp/a b (900 MB), /tmp/c (70 MB), /tmp/d (8 MB)"


@pytest.mark.parametrize("fstype,used_gb", [("tmpfs", 7), ("ext4", 12)])
def test_a_small_or_on_disk_tmp_stays_quiet(tmp_path, fstype, used_gb):
    out = _run(tmp_path, _df("51%", "50%", fstype=fstype, used_gb=used_gb), f"touch {tmp_path}/counted")
    assert len(out) == 1 and out[0].startswith("OK ")
    assert not (tmp_path / "counted").exists()


def test_the_memory_limit_can_be_raised(tmp_path, monkeypatch):
    monkeypatch.setenv("TMP_MEM_WARN_GB", "20")
    assert _run(tmp_path, _df("51%", "50%", fstype="tmpfs", used_gb=12))[0].startswith("OK ")


def test_running_out_of_inodes_is_still_counted_by_files(tmp_path):
    warned, hinted = _run(tmp_path, _df("99%", "50%", fstype="tmpfs", used_gb=12), _COUNTS)
    assert "filling up" in warned and "by file count: /tmp/a b (900 files)" in hinted
