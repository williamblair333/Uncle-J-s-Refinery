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
MODULES = ("service.py", "log.py", "cli.py", "telegram.py")


def test_pins_match_files():
    hint = "re-pin in qf-approver-setup.sh"
    block = re.search(r"^declare -A PIN=\((.*?)^\)", SETUP.read_text(), re.M | re.S)
    assert block, hint
    pins = re.findall(r"\[([^\]]+)\]=([0-9a-fA-F]+)(?=\s|$)", block[1])
    assert len(pins) == len(MODULES) + 1, hint
    assert {path for path, _ in pins} == {UNIT, *MODULES}, hint
    for path, pin in pins:
        digest = hashlib.sha256((SRC / path).read_bytes()).hexdigest()
        assert digest == pin, f"{path} changed, {hint}"


def test_setup_script_syntax():
    result = subprocess.run(["bash", "-n", SETUP], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_unit_matches_script():
    paths = dict(re.findall(r"^(LIB|SOCK|STATE|ETC)=(.+)$", SETUP.read_text(), re.M))
    lib = paths["LIB"]
    assert lib == "/usr/local/lib/qf-approver"
    lines = (SRC / UNIT).read_text().splitlines()
    command, = [line.removeprefix("ExecStart=") for line in lines if line.startswith("ExecStart=")]
    tokens = shlex.split(command)
    assert tokens[0] == "/usr/bin/python3"
    assert tokens[1:4] == ["-s", "-E", lib + "/service.py"]
    assert tokens[tokens.index("--socket") + 1] == paths["SOCK"]
    assert tokens[tokens.index("--state-dir") + 1] == paths["STATE"]
    assert tokens[tokens.index("--approval-dir") + 1] == paths["ETC"]
    assert "PrivateNetwork=yes" not in lines
    assert "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" in lines
    assert {
        "User=qf-approver", "Group=qf-approver-clients",
        "RuntimeDirectoryMode=0750", "StateDirectoryMode=0700",
        "NoNewPrivileges=yes", "ProtectHome=yes",
        # Group= is the clients group, so the token folder (root:qf-approver 0750) needs this.
        "SupplementaryGroups=qf-approver",
    } <= set(lines)


def test_exit_trap_removes_stage_on_explicit_exit():
    text = SETUP.read_text()
    traps = [line for line in text.splitlines() if line.startswith("trap ")]
    assert len(traps) == 1 and traps[0].endswith(" EXIT"), traps  # no ERR trap: `exit 1` wouldn't fire it
    with TemporaryDirectory() as tmp:
        stage = Path(tmp) / ".qf-approver.stage"
        stage.mkdir()
        (stage / "service.py").write_text("x")
        # The pin-mismatch path: stage made, then an explicit `exit 1`.
        snippet = f'STAGE=""\n{traps[0]}\nSTAGE={shlex.quote(str(stage))}\nexit 1\n'
        result = subprocess.run(["bash", "-c", snippet], capture_output=True, text=True)
        assert result.returncode == 1
        assert not stage.exists(), "stage folder left behind"
        assert "=== DONE QF-APPROVER-SETUP rc=1 " in result.stdout


def _connect(sock, deadline):
    """The socket file appears at bind(), but connecting is refused until listen(): retry until the deadline."""
    while True:
        client = socket.socket(socket.AF_UNIX)
        client.settimeout(10)
        try:
            client.connect(str(sock))
            return client
        except ConnectionRefusedError:
            client.close()
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
        except BaseException:
            client.close()
            raise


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
            with _connect(sock, deadline) as client:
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


def _archive_handoff_fn():
    text = SETUP.read_text()
    start = text.index("archive_handoff() {")
    return text[start:text.index("\n}\n", start) + 3]


def test_undo_archives_handoff_copies(tmp_path, monkeypatch):
    """q80: after a reinstall the new chain has no approval rows for old copies; undo archives them with a manifest,
    so the nightly check_handoff stays quiet instead of calling each one 'not approved'."""
    from scripts import qf_drift_audit as drift

    handoff = tmp_path / "qf-handoff"
    copy = handoff / "attorney" / "fig-1" / "2e6a50835ad6"
    (copy / "sub").mkdir(parents=True)
    (copy / "a.svg").write_bytes(b"figure")
    (copy / "sub" / "b.txt").write_bytes(b"notes")
    for p in sorted(copy.rglob("*"), reverse=True):
        p.chmod(0o555 if p.is_dir() else 0o444)
    copy.chmod(0o555)
    archive = tmp_path / "qf-handoff-archive"  # created by the function, 0700
    monkeypatch.setenv("QF_DRIFT_HANDOFF", str(handoff))
    undo = SETUP.read_text().split('if [ "$MODE" = --undo ]; then')[1].split('  rm -f "$ALOG"')[0]
    assert '  archive_handoff "$stamp"\n' in undo  # undo calls it, after the log and anchors are archived
    env = dict(HANDOFF=str(handoff), HANDOFF_ARCHIVE=str(archive), CLIENT="bill", PATH="/usr/bin:/bin")
    script = 'runuser() { shift 3; "$@"; }\n' + _archive_handoff_fn() + 'archive_handoff test\n'
    subprocess.run(["bash", "-euc", script], env=env, check=True)
    moved = archive / "test"
    assert not handoff.exists() and oct(archive.stat().st_mode & 0o777) == "0o700"
    sealed = moved / "attorney/fig-1/2e6a50835ad6"
    assert (sealed / "a.svg").read_bytes() == b"figure"
    assert oct(sealed.stat().st_mode & 0o777) == "0o555" and oct((sealed / "a.svg").stat().st_mode & 0o777) == "0o444"
    manifest = (archive / "test.sha256").read_text()  # beside the tree, not inside it
    assert "./attorney/fig-1/2e6a50835ad6/sub/b.txt" in manifest and manifest.count("\n") == 2
    assert not list(moved.rglob("*.sha256"))
    assert drift.check_handoff() == []
    # A second run finds nothing to do; an existing target refuses instead of nesting.
    out = subprocess.run(["bash", "-euc", script], env=env, capture_output=True, text=True, check=True).stdout
    assert "no handoff copies" in out
    handoff.mkdir()
    res = subprocess.run(["bash", "-euc", script], env=env, capture_output=True, text=True)
    assert res.returncode != 0 and "target exists" in res.stdout + res.stderr


def test_archive_handoff_mode_is_offered():
    text = SETUP.read_text()
    assert "setup|--undo|--archive-handoff)" in text
    block = text.split('if [ "$MODE" = --archive-handoff ]; then')[1].split("\nfi\n")[0]
    assert 'archive_handoff "$(date' in block and "exit 0" in block


def test_undo_archives_anchors(tmp_path, monkeypatch):
    from scripts import qf_drift_audit as drift

    monkeypatch.setenv("QF_DRIFT_STATE", str(tmp_path))
    anchors = tmp_path / "approver-anchors.log"
    anchors.write_text("1 aaaaaaaaaaaa aaaaaaaaaaaa now\n")
    anchors.chmod(0o640)
    before = anchors.stat()
    archive = tmp_path / "stage3"
    archive.mkdir()
    undo = SETUP.read_text().split('if [ "$MODE" = --undo ]; then')[1].split('  rm -f "$ALOG"')[0]
    # Exercise the archive step alone as the invoking user.
    block = undo[undo.index('  anchors='):]
    env = dict(LOG_DIR=str(tmp_path), BACKUP_DIR=str(archive), stamp="test", CLIENT="bill")
    subprocess.run(["bash", "-euc", 'runuser() { shift 3; "$@"; }\narchive_handoff() { :; }\n' + block], env=env, check=True)
    saved = archive / "qf-approver-anchors.test.log"
    assert saved.read_text() == "1 aaaaaaaaaaaa aaaaaaaaaaaa now\n"
    assert (saved.stat().st_uid, saved.stat().st_mode) == (before.st_uid, before.st_mode)
    assert not anchors.exists()
    assert drift.check_approver() == []


def test_preflight_checks_pins_before_undo(tmp_path):
    for name in (*MODULES, UNIT):
        target = tmp_path / name
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(SRC / name, target)
    script = re.sub(r"^SRC=.*$", f"SRC={shlex.quote(str(tmp_path))}", SETUP.read_text(), flags=re.M)
    command = ["bash", "-c", script, "setup", "--check-pins"]
    subprocess.run(command, check=True)
    (tmp_path / "log.py").write_text("changed")
    assert subprocess.run(command).returncode != 0
