"""Exercise the memweave freshness check with an isolated HOME."""
import os
import re
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(("wal_age_hours", "expected"), [(0, "fresh"), (72, "stale")])
def test_index_freshness_includes_wal(tmp_path, wal_age_hours, expected):
    index = tmp_path / ".uncle-j-memory" / ".memweave" / "index.sqlite"
    index.parent.mkdir(parents=True)
    wal = index.with_name("index.sqlite-wal")
    now = int(time.time())
    for path, age in ((index, 72), (wal, wal_age_hours)):
        path.touch()
        mtime = now - age * 3600
        os.utime(path, (mtime, mtime))

    source = (ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    function = re.search(r"^check_memweave_fresh\(\) \{\n.*?^\}$", source, re.M | re.S)
    assert function is not None, "check_memweave_fresh() missing from healthcheck.sh"
    stubs = """
step() { :; }
ok() { printf 'OK %s\n' "$*"; }
bad() { printf 'BAD %s\n' "$*"; }
hint() { :; }
record_fail() { printf 'FAIL %s\n' "$*"; }
"""
    result = subprocess.run(
        ["bash", "-c", f"{stubs}\n{function.group(0)}\ncheck_memweave_fresh"],
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "REPO_ROOT": str(ROOT)},
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )

    if expected == "fresh":
        assert result.stdout.splitlines() == ["OK memweave index fresh (0h old)"]
    else:
        status, failure = result.stdout.splitlines()
        assert status.startswith("BAD memweave index stale (72h old, >48h)")
        assert failure == "FAIL memweave-index-stale"
