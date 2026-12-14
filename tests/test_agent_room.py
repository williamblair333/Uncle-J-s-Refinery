"""The tracked room CLI keeps its data in AGENT_ROOM_DIR, not next to the code."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHAT = ROOT / "features/agent-room/chat.py"
KIT = ROOT / "features/agent-room/parity"


AS_ROOT = os.geteuid() == 0
# chat.py refuses to run as root by design (SETTLED.md, 12-08 identity decision); CI runs as root.


@pytest.mark.skipif(not AS_ROOT, reason="only meaningful as root")
def test_refuses_root(tmp_path):
    result = subprocess.run([sys.executable, "-B", str(CHAT), "post", "alice", "bob", "--text", "x"],
                            cwd=tmp_path, env=dict(os.environ, AGENT_ROOM_DIR=str(tmp_path / "room")),
                            capture_output=True, text=True, timeout=20)
    assert result.returncode != 0 and "root" in result.stderr
    assert not (tmp_path / "room" / "room.md").exists()


@pytest.fixture
def room(tmp_path):
    if AS_ROOT:
        pytest.skip("chat.py refuses root; covered by test_refuses_root")
    data = tmp_path / "room"
    env = dict(os.environ, AGENT_ROOM_DIR=str(data))

    def chat(*args, expected=0):
        result = subprocess.run([sys.executable, "-B", str(CHAT), *args], cwd=tmp_path, env=env,
                                capture_output=True, text=True, timeout=20)
        assert result.returncode == expected, result.stderr
        return result
    chat.data = data
    return chat


def test_post_then_wait(room):
    room("post", "alice", "bob", "--text", "hello bob")
    assert "hello bob" in room("wait", "bob", "0").stdout
    assert (room.data / "room.md").is_file()
    assert not (CHAT.parent / "room.md").exists()
    room("wait", "bob", "0", expected=2)


def test_who_lists_poster(room):
    room("post", "alice", "all", "--text", "checking in")
    assert "alice" in room("who").stdout.lower()


def test_cooldown(room):
    room("post", "alice", "all", "--text", "first")
    room("post", "alice", "all", "--text", "second", expected=4)


def test_room_shrink_resets_cursor(room):
    room("post", "alice", "bob", "--text", "one\ntwo\nthree\nfour")
    room("wait", "bob", "0")
    (room.data / "room.md").write_text("", encoding="utf-8")
    room("post", "carol", "bob", "--text", "fresh")
    assert "fresh" in room("wait", "bob", "0").stdout


def test_parity_self_check_writes_nothing_tracked(tmp_path):
    before = sorted(p.name for p in KIT.rglob("*"))
    result = subprocess.run([sys.executable, "-B", str(KIT / "run_parity.py"), "--self-check"],
                            cwd=tmp_path, capture_output=True, text=True, timeout=60,
                            env=dict(os.environ, PARITY_RUNS_DIR=str(tmp_path / "runs"),
                                     AGENT_ROOM_DIR=str(tmp_path / "room")))
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(p.name for p in KIT.rglob("*")) == before
