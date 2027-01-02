"""install.sh tries a download again. On 2027-01-02 one failed name lookup and one failed connection each ended an install."""
import re
import subprocess
from pathlib import Path

import pytest

INSTALL = (Path(__file__).resolve().parents[1] / "install.sh").read_text()
AGAIN = re.search(r"^again\(\) \{\n.*?^\}\n", INSTALL, re.S | re.M).group(0)


@pytest.mark.parametrize(("failures", "tries", "code"), [(0, 1, 0), (2, 3, 0), (9, 3, 1)])
def test_a_download_gets_three_tries_and_then_stops_the_install(tmp_path, failures, tries, code):
    script = f"""set -euo pipefail
{AGAIN}
flaky() {{ echo x >> {tmp_path}/tries; [ "$(wc -l < {tmp_path}/tries)" -gt {failures} ] || return 6; }}
again flaky
echo went on"""
    r = subprocess.run(["bash", "-c", script], env={"PATH": "/usr/bin:/bin", "INSTALL_RETRY_WAIT": "0"},
                       capture_output=True, text=True, timeout=30)
    assert (r.returncode, "went on" in r.stdout) == (code, code == 0), r.stderr
    assert len((tmp_path / "tries").read_text().split()) == tries
    assert r.stderr.count("trying again") == min(failures, 2)


def test_a_failed_download_of_uv_counts_as_failed(tmp_path):
    """It is a pipe into sh, which is content with no input at all."""
    line = re.search(r"^download_uv\(\).*$", INSTALL, re.M).group(0)
    (tmp_path / "curl").write_text("#!/bin/sh\nexit 7\n")
    (tmp_path / "curl").chmod(0o755)
    r = subprocess.run(["bash", "-c", f"set -euo pipefail\n{line}\nif download_uv; then echo fine; fi"],
                       env={"PATH": f"{tmp_path}:/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
    assert r.stdout == ""


def test_every_download_that_must_work_is_tried_again():
    bare = [x for x in INSTALL.splitlines() if not x.startswith("download_uv()")
            and re.match(r"\s*(\[.*\|\| )?(uv (sync|venv)|uv pip install --python \"\$STACK_ROOT/\.venv-memweave)\b|.*(?<!again )\bcurl -", x)]
    assert bare == []
    assert len(re.findall(r"\bagain (?:uv|download_uv|curl)\b", INSTALL)) == 9


def test_no_second_try_writes_into_a_pipe():
    """It would add its answer to the half one of the first try. download_uv is tried again as a whole."""
    joined = INSTALL.replace("\\\n", " ")
    assert [x for x in joined.splitlines() if re.search(r"\bagain \w.*[^|]\|[^|]", x)] == []
