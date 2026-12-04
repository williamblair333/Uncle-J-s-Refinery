"""Exercise agy detection without running the post-install checks."""

from pathlib import Path
import re
import shutil
import subprocess

import pytest


VERIFY = Path(__file__).resolve().parents[1] / "verify.sh"


@pytest.mark.parametrize(
    ("executable", "override", "found"),
    [
        (None, None, False),
        ("home/.local/bin/agy", None, True),
        ("bin/agy", None, True),
        ("custom-agy", "custom-agy", True),
        ("bin/agy", "non-executable-agy", False),
    ],
    ids=["missing", "local-bin", "path", "override", "invalid-override"],
)
def test_agy_bin(tmp_path, executable, override, found):
    env = {"HOME": str(tmp_path / "home"), "PATH": str(tmp_path / "bin")}
    if executable is not None:
        binary = tmp_path / executable
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.touch()
        binary.chmod(0o755)
    if override is not None:
        override_path = tmp_path / override
        if not override_path.exists():
            override_path.touch(mode=0o644)
        env["AGY_BIN"] = str(override_path)

    function = re.search(r"^agy_bin\(\) \{\n.*?^\}", VERIFY.read_text(), re.M | re.S)
    assert function is not None
    result = subprocess.run(
        [shutil.which("bash"), "-uc", function.group() + "\nagy_bin"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == (0 if found else 1), result.stderr
