"""scripts/jcodemunch-reindex.sh leaves neither its temp file nor its lock behind (59 temp files lay in /tmp on 2027-01-02)."""
import os
import pathlib
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "jcodemunch-reindex.sh"


@pytest.mark.parametrize("code", [0, 1])
def test_nothing_is_left_in_the_temp_folder(tmp_path, code):
    root, temp = tmp_path / "root", tmp_path / "tmp"
    (root / ".venv/bin").mkdir(parents=True)
    temp.mkdir()
    indexer = root / ".venv/bin/jcodemunch-mcp"
    indexer.write_text(f"#!/bin/sh\necho indexed\nexit {code}\n")
    indexer.chmod(0o755)
    done = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, timeout=30,
                          env={**os.environ, "QF_JCODEMUNCH_REINDEX_ROOT": str(root), "TMPDIR": str(temp)})
    assert done.returncode == code, done.stdout + done.stderr
    assert list(temp.iterdir()) == []
