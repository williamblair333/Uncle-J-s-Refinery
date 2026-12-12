import hashlib
import json
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

SRC = Path(__file__).resolve().parents[1] / "scripts" / "qf_approver"
SETUP = SRC / "deploy/qf-approver-setup.sh"
UNIT = "deploy/qf-approver.service"
MODULES = ("service.py", "log.py", "cli.py")


def test_pins_match_files():
    hint = "re-pin in qf-approver-setup.sh"
    block = re.search(r"^declare -A PIN=\((.*?)^\)", SETUP.read_text(), re.M | re.S)
    assert block, hint
    pins = re.findall(r"\[([^\]]+)\]=([0-9a-fA-F]+)(?=\s|$)", block[1])
    assert len(pins) == 4, hint
    assert {path for path, _ in pins} == {UNIT, *MODULES}, hint
    for path, pin in pins:
        digest = hashlib.sha256((SRC / path).read_bytes()).hexdigest()
        assert digest == pin, f"{path} changed, {hint}"


def test_setup_script_syntax():
    result = subprocess.run(["bash", "-n", SETUP], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_unit_matches_script():
    paths = dict(re.findall(r"^(LIB|SOCK|STATE)=(.+)$", SETUP.read_text(), re.M))
    lib = paths["LIB"]
    assert lib == "/usr/local/lib/qf-approver"
    lines = (SRC / UNIT).read_text().splitlines()
    command, = [line.removeprefix("ExecStart=") for line in lines if line.startswith("ExecStart=")]
    tokens = shlex.split(command)
    assert tokens[0] == "/usr/bin/python3"
    assert tokens[1:4] == ["-s", "-E", lib + "/service.py"]
    assert tokens[tokens.index("--socket") + 1] == paths["SOCK"]
    assert tokens[tokens.index("--state-dir") + 1] == paths["STATE"]
    assert {
        "User=qf-approver", "Group=qf-approver-clients",
        "RuntimeDirectoryMode=0750", "StateDirectoryMode=0700",
        "NoNewPrivileges=yes", "ProtectHome=yes",
    } <= set(lines)


def test_installed_layout_round_trip(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    for name in MODULES:
        shutil.copyfile(SRC / name, lib / name)
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    state = tmp_path / "state"
    python = [sys.executable, "-s", "-E"]
    # Keep the Unix socket path short even with a long pytest base directory.
    with TemporaryDirectory(dir="/tmp") as root:
        sock = Path(root) / "s"
        proc = subprocess.Popen(
            [*python, lib / "service.py", "--socket", sock, "--state-dir", state,
             "--spend-cap-usd", "0"], cwd=cwd,
        )
        try:
            deadline = time.monotonic() + 10
            while not sock.is_socket():
                assert proc.poll() is None, f"service exited with {proc.returncode}"
                assert time.monotonic() < deadline, "socket did not appear within 10 seconds"
                time.sleep(0.05)

            request = dict(op="request", action="publish", figure="setup-proof", invention=False,
                           item_sha256="0" * 64, dest="other", cost_usd=0, wrapper="qf-approver-setup")
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(10)
                client.connect(str(sock))
                client.sendall(json.dumps(request).encode() + b"\n")
                with client.makefile("r") as reader:
                    reply = reader.readline()
            assert 0 <= reply.find('"ok": true') < reply.find('"decision": "blocked"'), reply

            result = subprocess.run(
                [*python, lib / "cli.py", "verify", "--log", state / "actions.log"],
                cwd=cwd, capture_output=True, text=True, timeout=5,
            )
            assert result.returncode == 0, result.stderr
            assert result.stdout.startswith("ok 1 lines")
        finally:
            proc.terminate()
            proc.wait(timeout=5)
