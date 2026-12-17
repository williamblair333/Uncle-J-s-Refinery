import datetime
import json
import os
import shlex
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[1]
NOW = datetime.datetime.now(datetime.timezone.utc)
JOB_ID = "work-" + NOW.strftime("%Y%m%dT%H%M%S") + "-" + "0" * 16
JOB_NAME = JOB_ID + ".json"
KEYS = {"id", "ts", "chat_id", "message_id", "prompt"}


def executable(path, source):
    path.write_text(source)
    path.chmod(0o755)
    return path


@pytest.fixture
def setup(tmp_path):
    root = tmp_path / "project"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    (root / "state").mkdir()
    (root / "lib").mkdir()
    for script in ("telegram-gateway-poll.sh", "work-spool-drain.sh"):
        shutil.copy2(REPO / "scripts" / script, scripts)
    shutil.copytree(REPO / "scripts" / "lib", scripts / "lib")
    for library in ("notify.sh", "notify-telegram.sh"):
        shutil.copy2(REPO / "lib" / library, root / "lib")
    clone = tmp_path / "agent"
    subprocess.run(["git", "init", "-q", str(clone)], check=True)
    spool = tmp_path / "spool"
    spool.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    claude = executable(
        bin_dir / "claude",
        '#!/bin/bash\n'
        'if [[ "$1" == --dangerously-skip-permissions && "$PWD" == */agent ]]; then\n'
        '[[ ! -v TELEGRAM_BOT_TOKEN ]] || exit 1\n'
        '[[ ! -v TG_WORK_SPOOL_DIR ]] || exit 1\n'
        '[[ ! -v OTHER_CREDENTIAL ]] || exit 1\n'
        'fi\n'
        'printf "%s\\0" "$PWD" "$@" >> '
        + shlex.quote(str(tmp_path / "claude.log")) + "\n"
        'printf "<b>hello & goodbye</b>\\n"\n',
    )
    executable(
        bin_dir / "curl",
        '#!/bin/sh\n'
        'cat >/dev/null\n'
        'for arg do\n'
        '    case "$arg" in\n'
        '        @*) cat "${arg#@}" > "$NOTIFY_LOG"; exit ;;\n'
        '    esac\n'
        'done\n'
        'cat "$UPDATES_FILE"\n'
        'printf "\\n200"\n',
    )
    (tmp_path / "sitecustomize.py").write_text(
        "import io, os, urllib.request\n"
        "def fake_urlopen(req, **kwargs):\n"
        "    with open(os.environ['GATEWAY_LOG'], 'ab') as f:\n"
        "        f.write(req.data + b'\\n')\n"
        "    response = io.BytesIO(b'{\"ok\":true}')\n"
        "    response.status = int(os.environ.get('SEND_STATUS', '200'))\n"
        "    return response\n"
        "urllib.request.urlopen = fake_urlopen\n"
    )
    env = dict(
        os.environ,
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        PYTHONPATH=str(tmp_path),
        TELEGRAM_BOT_TOKEN="123:fixture",
        TELEGRAM_CHAT_ID="555",
        CLAUDE_BIN=str(claude),
        CLAUDE_LOG=str(tmp_path / "claude.log"),
        NOTIFY_LOG=str(tmp_path / "notify.log"),
        NOTIFY_CHANNEL="telegram",
        GATEWAY_LOG=str(tmp_path / "gateway.log"),
        UPDATES_FILE=str(tmp_path / "updates.json"),
        PROJ_ROOT=str(root),
        QF_TELEGRAM_GATEWAY_POLL_ROOT=str(root),
        AGENT_WORK_CLONE=str(clone),
        QF_TELEGRAM_WORK_ROOT=str(clone),
        WORK_SPOOL_WRITER_UID=str(os.getuid()),
        WORK_SPOOL_TIMEOUT="5",
        OTHER_CREDENTIAL="fixture",
    )
    env.pop("TG_WORK_SPOOL_DIR", None)
    return root, spool, clone, env


def run(setup, script):
    root, _, _, env = setup
    return subprocess.run(
        ["bash", str(root / "scripts" / script)],
        env=env, capture_output=True, text=True, timeout=15,
    )


def poll(setup, chat=555, prompt="/work hello", enabled=True):
    _, spool, _, env = setup
    if enabled:
        env.setdefault("TG_WORK_SPOOL_DIR", str(spool))
    msg = dict(message_id=42, chat={"id": chat}, date=int(time.time()), text=prompt)
    update = {"update_id": 1, "message": msg}
    Path(env["UPDATES_FILE"]).write_text(json.dumps({"ok": True, "result": [update]}))
    result = run(setup, "telegram-gateway-poll.sh")
    assert result.returncode == 0, result.stderr
    return [json.loads(line)["text"] for line in
            Path(env["GATEWAY_LOG"]).read_text().splitlines()]


def drain(setup, *, check_install=False):
    root, spool, _, env = setup
    env["TG_WORK_SPOOL_DIR"] = str(spool)
    if check_install:
        return run(setup, "work-spool-drain.sh")

    # The fixture checkout belongs to the test user. Stub only the install
    # check here. The wrapper refusal tests run without this stub.
    module = root / "scripts" / "lib" / "work_spool.py"
    bootstrap = """
import runpy
import sys
from unittest.mock import patch

from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).parent))
spool = runpy.run_path(sys.argv[1])
with patch.dict(spool["drain"].__globals__, validate_install=lambda *args: None):
    try:
        spool["drain"](sys.argv[2])
    except ValueError as error:
        sys.exit(str(error))
"""
    return subprocess.run(
        ["/usr/bin/python3", "-I", "-B", "-c", bootstrap, str(module), str(spool)],
        env=env, capture_output=True, text=True, timeout=23,
    )


def write_job(spool, name=JOB_NAME, **overrides):
    job = dict(id=name[:-5], ts=NOW.isoformat(timespec="seconds"), chat_id=-777,
               message_id=42, prompt="Write a summary & keep quotes literal")
    job.update(overrides)
    path = spool / name
    path.write_text(json.dumps(job))
    path.chmod(0o640)
    return path


def test_gateway_inline_by_default(setup):
    root, spool, _, env = setup
    work = root.parent / "inline"
    work.mkdir()
    env["QF_TELEGRAM_WORK_ROOT"] = str(work)
    poll(setup, enabled=False)
    args = Path(env["CLAUDE_LOG"]).read_bytes().split(b"\0")
    assert args[0] == os.fsencode(work)
    assert args[-2] == b"hello"
    assert list(spool.iterdir()) == []


def test_gateway_queues_sanitized_work(setup):
    _, spool, _, env = setup
    replies = poll(setup, prompt="/work h\u200bello")
    path, = spool.iterdir()
    job = json.loads(path.read_text())
    assert job.keys() == KEYS
    assert path.name == job["id"] + ".json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert (job["chat_id"], job["message_id"], job["prompt"]) == (555, 42, "hello")
    assert replies == [f"Queued /work ({job['id']})"]
    assert not Path(env["CLAUDE_LOG"]).exists()


def test_unauthorized_chat_cannot_queue(setup):
    _, spool, _, env = setup
    assert "unauthorized chat_id" in poll(setup, chat=999)[0]
    assert list(spool.iterdir()) == []
    assert not Path(env["CLAUDE_LOG"]).exists()


@pytest.mark.parametrize("kind", ["relative", "symlink", "world-writable"])
def test_gateway_refuses_invalid_spool(setup, kind):
    _, spool, _, env = setup
    if kind == "relative":
        env["TG_WORK_SPOOL_DIR"] = "spool"
    elif kind == "symlink":
        link = spool.with_name("linked")
        link.symlink_to(spool)
        env["TG_WORK_SPOOL_DIR"] = str(link) + "/"
    else:
        spool.chmod(0o777)
    assert "Could not queue /work" in poll(setup)[0]
    assert list(spool.iterdir()) == []
    assert not Path(env["CLAUDE_LOG"]).exists()


def test_wrong_spool_owner_is_refused(setup):
    _, spool, _, env = setup
    job = write_job(spool)
    env["WORK_SPOOL_WRITER_UID"] = str(os.getuid() + 1)
    result = drain(setup)
    assert result.returncode != 0
    assert "owned by the writer" in result.stderr
    assert job.exists()
    assert not Path(env["CLAUDE_LOG"]).exists()
    assert not Path(env["NOTIFY_LOG"]).exists()


@pytest.mark.parametrize("kind", ["symlink", "hard link", "oversize", "bad JSON", "extra keys"])
def test_owned_invalid_jobs_go_to_failed(setup, kind):
    _, spool, _, env = setup
    path = spool / JOB_NAME
    target = spool.parent / "target"
    if kind == "symlink":
        target.write_text("unchanged")
        path.symlink_to(target)
    elif kind == "hard link":
        write_job(spool)
        os.link(path, target)
    elif kind == "oversize":
        path.write_bytes(b"x" * 8193)
    elif kind == "bad JSON":
        path.write_text("{")
    else:
        write_job(spool, extra=True)
    if kind in ("oversize", "bad JSON"):
        path.chmod(0o640)
    result = drain(setup)
    assert result.returncode == 0, result.stderr
    failed = spool / "failed" / JOB_NAME
    assert failed.is_file() and not failed.is_symlink()
    assert json.loads(failed.read_text())["status"] == "refused"
    assert stat.S_IMODE(failed.stat().st_mode) == 0o600
    if kind == "symlink":
        assert target.read_text() == "unchanged"
    assert not os.path.lexists(path)
    assert not Path(env["CLAUDE_LOG"]).exists()
    assert not Path(env["NOTIFY_LOG"]).exists()


def test_bad_filename_is_left_unopened(setup):
    _, spool, _, env = setup
    job = write_job(spool, "work-bad.json")
    result = drain(setup)
    assert result.returncode == 0, result.stderr
    assert "ignoring invalid job filename" in result.stderr
    assert job.exists()
    assert not Path(env["CLAUDE_LOG"]).exists()


def test_drain_runs_one_job_in_agent_clone_and_replies(setup):
    _, spool, clone, env = setup
    job = write_job(spool)
    next_job = write_job(spool, JOB_NAME.replace("0.json", "1.json"))
    result = drain(setup)
    assert result.returncode == 0, result.stderr
    args = Path(env["CLAUDE_LOG"]).read_bytes().split(b"\0")
    assert args[0] == os.fsencode(clone)
    assert args[1].endswith(b"skip-permissions")
    assert args[-3:] == [b"-p", b"Write a summary & keep quotes literal", b""]
    assert json.loads(Path(env["NOTIFY_LOG"]).read_text()) == {
        "chat_id": "-777",
        "text": "&lt;b&gt;hello &amp; goodbye&lt;/b&gt;",
        "parse_mode": "HTML",
    }
    assert (spool / "done" / job.name).is_file()
    assert next_job.is_file()
    lock, = (spool / "processing").iterdir()
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600


def test_timeout_notifies_and_archives_as_failed(setup):
    _, spool, _, env = setup
    job = write_job(spool)
    child_pid = spool.parent / "child.pid"
    claude = Path(env["CLAUDE_BIN"])
    # Bypass the inner timeout to exercise the independent Python backstop.
    executable(claude.with_name("timeout"), '#!/bin/bash\nshift 3\nexec "$@"\n')
    executable(
        claude,
        '#!/bin/bash\n'
        "setsid bash -c 'echo \"$$\" > \"$1\"; exec sleep 60' child "
        + shlex.quote(str(child_pid)) + ' &\nexec sleep 60\n',
    )
    env["WORK_SPOOL_TIMEOUT"] = "1"
    started = time.monotonic()
    try:
        result = drain(setup)
        assert time.monotonic() - started < 22
        assert result.returncode == 0, result.stderr
        assert (spool / "failed" / job.name).is_file()
        assert "timed out" in Path(env["NOTIFY_LOG"]).read_text()
        assert child_pid.exists()
        next_job = write_job(spool, JOB_NAME.replace("0.json", "1.json"))
        executable(claude, '#!/bin/bash\necho finished\n')
        assert drain(setup).returncode == 0
        assert (spool / "done" / next_job.name).is_file()
    finally:
        if child_pid.exists():
            try:
                os.kill(int(child_pid.read_text()), 9)
            except ProcessLookupError:
                pass


def test_reply_is_capped_after_html_escape(setup):
    _, spool, _, env = setup
    write_job(spool)
    source = '#!/usr/bin/python3\nprint("&" * 70000)\n'
    executable(Path(env["CLAUDE_BIN"]), source)
    result = drain(setup)
    assert result.returncode == 0, result.stderr
    reply = json.loads(Path(env["NOTIFY_LOG"]).read_text())["text"]
    assert reply == "&amp;" * (4096 // len("&amp;"))


def test_install_inside_clone_is_refused(setup):
    root, spool, clone, env = setup
    shutil.copytree(root, clone, dirs_exist_ok=True)
    env["TG_WORK_SPOOL_DIR"] = str(spool)
    result = run((clone, spool, clone, env), "work-spool-drain.sh")
    assert result.returncode != 0
    assert "install must be outside AGENT_WORK_CLONE" in result.stderr


def test_writable_install_is_refused(setup):
    root, spool, _, env = setup
    alternate = spool.parent / "alternate"
    shutil.copytree(root, alternate)
    env["WORK_SPOOL_INSTALL_ROOT"] = str(alternate)
    result = drain(setup, check_install=True)
    assert result.returncode != 0
    assert "install is writable" in result.stderr
    assert str(alternate) in result.stderr


def test_archive_and_repeated_id_are_refused(setup):
    _, spool, _, env = setup
    job = write_job(spool)
    original = job.read_bytes()
    assert drain(setup).returncode == 0
    receipt = spool / "done" / job.name
    assert stat.S_IMODE(receipt.stat().st_mode) == 0o600
    assert stat.S_IMODE((spool / "seen" / JOB_ID).stat().st_mode) == 0o600
    first_run = Path(env["CLAUDE_LOG"]).read_bytes()

    # The test writer and drainer share a UID, so the ledger rejects the
    # moved receipt even when the file owner check accepts it.
    receipt.rename(job)
    for replay in range(2):
        if replay:
            job.write_bytes(original)
            job.chmod(0o640)
        result = drain(setup)
        assert result.returncode == 0, result.stderr
        assert "job ID already seen" in result.stderr
        assert not job.exists()
        assert Path(env["CLAUDE_LOG"]).read_bytes() == first_run


def test_old_job_is_refused(setup):
    _, spool, _, env = setup
    old = NOW - datetime.timedelta(hours=2)
    name = JOB_NAME.replace(NOW.strftime("%Y%m%dT%H%M%S"), old.strftime("%Y%m%dT%H%M%S"))
    job = write_job(spool, name, ts=old.isoformat(timespec="seconds"))
    result = drain(setup)
    assert result.returncode == 0, result.stderr
    assert "outside the allowed age" in result.stderr
    assert (spool / "failed" / job.name).is_file()
    assert not Path(env["CLAUDE_LOG"]).exists()


def test_project_checkout_is_refused(setup):
    root, spool, _, env = setup
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    env["AGENT_WORK_CLONE"] = str(root)
    job = write_job(spool)
    result = drain(setup)
    assert result.returncode != 0
    assert "outside PROJ_ROOT" in result.stderr
    assert job.is_file()
    assert not Path(env["CLAUDE_LOG"]).exists()
