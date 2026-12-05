import hashlib
import importlib
import json
from pathlib import Path
import subprocess
from threading import Event

import pytest


REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def checker(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    monkeypatch.setenv("SUDO_HANDOFF_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.delenv("SUDO_HANDOFF_CHECK", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    return importlib.import_module("sudo_handoff_check")


@pytest.fixture
def script(tmp_path):
    path = tmp_path / "scratchpad" / "x.sh"
    path.parent.mkdir()
    path.write_bytes(b"#!/bin/sh\n")
    return path


def handoff(script, suffix=""):
    return {"last_assistant_message": f"sudo bash {script}\n{suffix}"}


def digest(script):
    return hashlib.sha256(script.read_bytes()).hexdigest()


def test_missing_hash_blocks_and_logs(checker, script, tmp_path):
    verdict = checker.decide(dict(handoff(script), cwd=str(tmp_path)))
    assert verdict["decision"] == "block"
    assert f"{script} (no hash)" in verdict["reason"]
    assert verdict["reason"].splitlines()[2].strip() == f"review sha256 {digest(script)}"
    log = (tmp_path / "log.jsonl").read_text()
    record, = map(json.loads, log.splitlines())
    assert record == {"ts": record["ts"], "cwd": str(tmp_path), "paths": 1, "reasons": ["no hash"]}
    assert "sudo bash" not in log
    assert str(script) not in log
    assert "sudo bash" not in verdict["reason"]


@pytest.mark.parametrize("style", ["review", "sha256sum"])
def test_current_hash_passes(checker, script, style):
    prefix = "review sha256" if style == "review" else f"sha256sum {script}"
    assert checker.decide(handoff(script, f"{prefix}\n{digest(script)}")) is None


def test_stale_hash_blocks(checker, script):
    hook = handoff(script, f"review sha256 {digest(script)}")
    script.write_bytes(b"#!/bin/sh\ntrue\n")
    reason = checker.decide(hook)["reason"]
    assert "hash mismatch" in reason
    assert f"review sha256 {digest(script)}" in reason


def test_unassociated_checksum_blocks(checker, script):
    hook = handoff(script, f"{digest(script)}\nsha256sum {script}")
    assert "no hash" in checker.decide(hook)["reason"]


@pytest.mark.parametrize("kind", ["directory", "missing", "oversize"])
def test_unverifiable_path_blocks(checker, script, kind):
    script.unlink()
    if kind == "directory":
        script.mkdir()
    if kind == "oversize":
        with script.open("wb") as file:
            file.truncate(checker.MAX_BYTES + 1)
    reason = checker.decide(handoff(script, "review sha256 " + "a" * 64))["reason"]
    assert f"{script} (unverifiable)" in reason
    assert "review sha256" not in reason


def test_slow_file_blocks(checker, script, monkeypatch):
    release = Event()
    monkeypatch.setattr(checker, "HASH_TIMEOUT", 0.01)
    monkeypatch.setattr(checker, "_read_hash", lambda path: release.wait())
    try:
        assert "unverifiable" in checker.decide(handoff(script))["reason"]
    finally:
        release.set()


def test_systemctl_passes(checker):
    assert checker.decide({"last_assistant_message": "sudo systemctl restart foo"}) is None


def test_active_stop_passes(checker, script):
    assert checker.decide(dict(handoff(script), stop_hook_active=True)) is None


@pytest.mark.parametrize(("variable", "value"), [
    ("SUDO_HANDOFF_CHECK", "off"),
    ("CLAUDE_CODE_ENTRYPOINT", "sdk-cli"),
])
def test_disabled_hook_passes(checker, script, monkeypatch, variable, value):
    monkeypatch.setenv(variable, value)
    assert checker.decide(handoff(script)) is None


def transcript(tmp_path, *messages):
    path = tmp_path / "session.jsonl"
    entries = [{"type": "assistant", "message": {"content": [
        {"type": "text", "text": message},
    ]}} for message in messages]
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    return str(path)


def test_explicit_message_takes_precedence(checker, script, tmp_path):
    path = transcript(tmp_path, handoff(script)["last_assistant_message"], "Done.")
    hook = {"last_assistant_message": "All set.", "transcript_path": path}
    assert checker.decide(hook) is None
    assert checker.decide(dict(handoff(script), transcript_path=path))["decision"] == "block"


def test_transcript_uses_only_last_assistant(checker, script, tmp_path):
    command = handoff(script)["last_assistant_message"]
    path = transcript(tmp_path, command, "Done.")
    assert checker.decide({"transcript_path": path}) is None
    path = transcript(tmp_path, f"review sha256 {digest(script)}", command)
    assert "no hash" in checker.decide({"transcript_path": path})["reason"]


def test_exception_fails_open(checker, script, monkeypatch):
    def fail(path):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(checker, "_read_hash", fail)
    assert checker.decide(handoff(script)) is None


@pytest.mark.parametrize("valid", [True, False])
def test_symlinked_wrapper(checker, tmp_path, script, valid):
    wrapper = tmp_path / "sudo-handoff-check.sh"
    wrapper.symlink_to(REPO / "hooks/discipline/sudo-handoff-check.sh")
    result = subprocess.run(
        ["bash", str(wrapper)], input=json.dumps(handoff(script)) if valid else "{",
        capture_output=True, text=True, check=True,
    )
    assert not result.stderr
    if valid:
        assert json.loads(result.stdout)["decision"] == "block"
    else:
        assert not result.stdout
