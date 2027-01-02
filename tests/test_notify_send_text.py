"""notify_send_text must report a failed Telegram send (it used to end in `|| true`)."""
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _run(tmp_path, curl_exit, token="123:abc_DEF-9"):
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    curl = fakebin / "curl"
    curl.write_text(f"#!/bin/sh\ncat >/dev/null\nexit {curl_exit}\n")
    curl.chmod(0o755)
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    env = {
        **os.environ,
        "PATH": f"{fakebin}:{os.environ['PATH']}",
        "TELEGRAM_BOT_TOKEN": token,
        "TELEGRAM_CHAT_ID": "42",
        "TMPDIR": str(tmpdir),
    }
    script = f'source "{ROOT}/lib/notify.sh"; notify_send_text "hello <b>x</b>"'
    r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
    return r.returncode


def _leftovers(tmp_path):
    return sorted((tmp_path / "tmp").glob("tg_textpayload_*.json"))


def test_success_returns_zero(tmp_path):
    before = _leftovers(tmp_path)
    assert _run(tmp_path, 0) == 0
    assert _leftovers(tmp_path) == before


def test_http_failure_returns_nonzero(tmp_path):
    before = _leftovers(tmp_path)
    assert _run(tmp_path, 22) == 22
    assert _leftovers(tmp_path) == before, "payload temp file left behind on failure"


def test_malformed_token_returns_nonzero(tmp_path):
    assert _run(tmp_path, 0, token="not a token") != 0


def test_polling_without_keys_is_an_error_not_the_end_of_the_caller():
    env = {k: v for k, v in os.environ.items() if not k.startswith("TELEGRAM_")}
    script = f'set -u; source "{ROOT}/lib/notify.sh"; notify_poll_reply 1 || echo "the caller goes on"'
    r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
    assert r.stdout == "the caller goes on\n" and "TELEGRAM_BOT_TOKEN is not set" in r.stderr


def test_failure_does_not_fail_session_notify_stop_hook(tmp_path):
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    (fakebin / "curl").write_text("#!/bin/sh\ncat >/dev/null\nexit 7\n")
    (fakebin / "curl").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fakebin}:{os.environ['PATH']}",
        "TELEGRAM_BOT_TOKEN": "123:abc",
        "TELEGRAM_CHAT_ID": "42",
        "CLAUDE_NOTIFY_ON_STOP": "1",
    }
    r = subprocess.run(
        ["bash", str(ROOT / "scripts/session-notify.sh")],
        input='{"session_id":"abcdef123"}', env=env, capture_output=True, text=True,
    )
    assert r.returncode == 0
    assert "Telegram send failed" in r.stderr


@pytest.mark.parametrize("call", ["notify_send_text hello", "notify_send_pitch hello '[]'"])
@pytest.mark.parametrize("missing,kept", [("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"),
                                          ("TELEGRAM_CHAT_ID", "TELEGRAM_BOT_TOKEN")])
def test_an_unset_key_is_named_and_does_not_end_the_caller(tmp_path, call, missing, kept):
    """2026-11-15: a result notice under `set -u` ended its script at the unset variable."""
    curl = tmp_path / "curl"
    curl.write_text(f"#!/bin/sh\ntouch {tmp_path}/sent\n")
    curl.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TMPDIR": str(tmp_path), kept: "5550123"}
    env.pop(missing, None)
    script = f'set -euo pipefail; source "{ROOT}/lib/notify.sh"; {call} || echo "rc $?"; echo went on'
    done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=20)
    assert done.stdout.splitlines() == ["rc 1", "went on"], done.stderr
    assert done.stderr.splitlines() == [f"[notify] {missing} is not set: message not sent"]
    assert not (tmp_path / "sent").exists() and [p.name for p in tmp_path.iterdir()] == ["curl"]
