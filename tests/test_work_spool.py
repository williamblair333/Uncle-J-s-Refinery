import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[1]
JOB_ID = "work-20261210T120000-" + "0" * 16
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
        'printf "%s\\0" "$PWD" "$@" >> "$CLAUDE_LOG"\n'
        'if [[ -n "${CLAUDE_DELAY:-}" ]]; then sleep "$CLAUDE_DELAY"; fi\n'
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
        'cat "$UPDATES_FILE"\n',
    )
    (tmp_path / "sitecustomize.py").write_text(
        "import io, os, urllib.request\n"
        "def fake_urlopen(req, **kwargs):\n"
        "    with open(os.environ['GATEWAY_LOG'], 'ab') as f:\n"
        "        f.write(req.data + b'\\n')\n"
        "    return io.BytesIO(b'{}')\n"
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
        WORK_SPOOL_WRITER_UID=str(os.getuid()),
        WORK_SPOOL_TIMEOUT="5",
    )
    env.pop("TG_WORK_SPOOL_DIR", None)
    env.pop("CLAUDE_DELAY", None)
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


def drain(setup):
    _, spool, _, env = setup
    env["TG_WORK_SPOOL_DIR"] = str(spool)
    return run(setup, "work-spool-drain.sh")


def write_job(spool, name=JOB_NAME, **overrides):
    job = dict(id=name[:-5], ts="2026-12-10T12:00:00+00:00", chat_id=-777,
               message_id=42, prompt="Write a summary & keep quotes literal")
    job.update(overrides)
    path = spool / name
    path.write_text(json.dumps(job))
    path.chmod(0o640)
    return path


def test_gateway_inline_by_default(setup):
    root, spool, _, env = setup
    poll(setup, enabled=False)
    args = Path(env["CLAUDE_LOG"]).read_bytes().split(b"\0")
    assert args[0] == os.fsencode(root)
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


def test_wrong_writer_uid_is_left_in_queue(setup):
    _, spool, _, env = setup
    job = write_job(spool)
    env["WORK_SPOOL_WRITER_UID"] = str(os.getuid() + 1)
    result = drain(setup)
    assert result.returncode == 0, result.stderr
    assert "leaving refused entry" in result.stderr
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
    if kind == "symlink":
        assert failed.is_symlink()
        assert target.read_text() == "unchanged"
    else:
        assert failed.is_file()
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
    assert list((spool / "processing").iterdir()) == []


def test_timeout_notifies_and_archives_as_failed(setup):
    _, spool, _, env = setup
    job = write_job(spool)
    env.update(WORK_SPOOL_TIMEOUT="1", CLAUDE_DELAY="10")
    result = drain(setup)
    assert result.returncode == 0, result.stderr
    assert (spool / "failed" / job.name).is_file()
    assert "timed out" in Path(env["NOTIFY_LOG"]).read_text()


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
