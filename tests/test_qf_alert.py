"""scripts/qf-alert.sh: one Telegram message, creds loaded by the script, token never on argv, stdout or the log.

A stub `curl` on PATH records its argv and stdin and answers with an HTTP code; the stack root is a temp dir with a
fake .env (QF_ALERT_ROOT), so no network and no real credentials.
"""
import json
import os
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "qf-alert.sh"
TOKEN = "123456:AAbb_cc-DD"
CHAT = "-1009876"


def make(tmp_path, code="200", env_text=None):
    root = tmp_path / "root"
    (root / "state").mkdir(parents=True)
    (root / ".env").write_text(env_text if env_text is not None else
                               f"OTHER=x\nTELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID=\"{CHAT}\"\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    rec = tmp_path / "rec"
    rec.mkdir()
    curl = bin_dir / "curl"
    # Records argv, the -K config from stdin, and the --data-binary body (a file path from process substitution).
    curl.write_text(f"""#!/bin/bash
printf '%s\\n' "$@" > {rec}/argv
cat > {rec}/stdin
prev=""
for a in "$@"; do [ "$prev" = --data-binary ] && cat "${{a#@}}" > {rec}/body; prev=$a; done
printf '{code}'
""")
    curl.chmod(0o755)
    env = dict(os.environ, QF_ALERT_ROOT=str(root), PATH=f"{bin_dir}:{os.environ['PATH']}")
    return root, rec, env


def run(env, *args):
    return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=30)


def test_sends_and_logs_without_leaking_the_token(tmp_path):
    root, rec, env = make(tmp_path)
    r = run(env, "C6 needs you:\nbash x.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "SENT"
    assert f"bot{TOKEN}/sendMessage" in (rec / "stdin").read_text()      # token only via -K stdin
    assert TOKEN not in (rec / "argv").read_text()
    body = json.loads((rec / "body").read_text())
    assert body["chat_id"] == CHAT and body["text"] == "C6 needs you:\nbash x.sh"
    log = (root / "state" / "qf-alert.log").read_text()
    assert "\tSENT\t200\tC6 needs you: bash x.sh\n" in log
    for out in (r.stdout, r.stderr, log):
        assert TOKEN not in out and CHAT not in out


def test_http_error_is_fail_and_logged(tmp_path):
    root, _, env = make(tmp_path, code="401")
    r = run(env, "hello")
    assert r.returncode == 1 and r.stdout.startswith("FAIL")
    assert "\tFAIL\t401\thello" in (root / "state" / "qf-alert.log").read_text()


def test_missing_creds_fail_without_calling_curl(tmp_path):
    root, rec, env = make(tmp_path, env_text="OTHER=1\n")
    r = run(env, "hello")
    assert r.returncode == 1 and "missing" in r.stdout
    assert not (rec / "argv").exists()


def test_malformed_token_refused(tmp_path):
    _, rec, env = make(tmp_path, env_text=f'TELEGRAM_BOT_TOKEN=bad"\nurl = "x\nTELEGRAM_CHAT_ID={CHAT}\n')
    r = run(env, "hello")
    assert r.returncode == 1 and "format" in r.stdout
    assert not (rec / "argv").exists()


@pytest.mark.parametrize("args", [[], [""], ["a", "b"]])
def test_usage(tmp_path, args):
    _, _, env = make(tmp_path)
    assert run(env, *args).returncode == 2


def test_long_text_is_cut(tmp_path):
    _, rec, env = make(tmp_path)
    assert run(env, "x" * 5000).returncode == 0
    assert len(json.loads((rec / "body").read_text())["text"]) == 4001
