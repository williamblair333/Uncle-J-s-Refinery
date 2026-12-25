import json
import os
from pathlib import Path
import shutil

import pytest

from tests.test_work_spool import REPO, executable, poll, run, setup


@pytest.fixture
def gateway(setup, tmp_path):
    root, _, _, env = setup
    for key in ("UJ_SECRETS_FILE", "UJ_STATE_DIR", "QF_TELEGRAM_WORK_ROOT"):
        env.pop(key, None)
    env["HOME"] = str(tmp_path)
    (tmp_path / ".claude/skills").mkdir(parents=True)
    (root / "config").mkdir()
    shutil.copy(REPO / "config/telegram-agents.toml", root / "config")
    executable(tmp_path / "bin/curl",
               '#!/bin/sh\ncat >> "$HOME/calls"\ncat "$UPDATES_FILE"\n'
               'case "$*" in *http_code*) printf "\\n%s" "${POLL_STATUS:-200}";; esac\n')
    Path(env["UPDATES_FILE"]).write_text('{"ok":true,"result":[]}')
    return setup


def test_child_credentials(gateway, tmp_path):
    env = gateway[3]
    # Only dump the fixture environment, never inherited developer credentials.
    keep = {"PATH", "UJ_HEARTBEAT_DIR", "HOME", "PYTHONPATH", "CLAUDE_BIN", "CLAUDE_LOG", "GATEWAY_LOG",
            "UPDATES_FILE", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"}
    for key in env.keys() - keep:
        del env[key]
    for binary in ("curl", "claude"):
        path = tmp_path / "bin" / binary
        header, body = path.read_text().split("\n", 1)
        record = '{ env; printf "%s\\n" "$@"; } > "$HOME/' + binary + '.dump"\n'
        executable(path, header + "\n" + record + body)
    poll(gateway, prompt="hello", enabled=False)
    dumps = [(tmp_path / f"{binary}.dump").read_text() for binary in ("curl", "claude")]
    for dump in dumps:
        assert env["TELEGRAM_BOT_TOKEN"] not in dump
        assert "TELEGRAM_BOT_TOKEN=" not in dump
        assert "TELEGRAM_CHAT_ID=" not in dump


def test_poll_redirect(gateway):
    root, _, _, env = gateway
    env["POLL_STATUS"] = "302"
    offset = root / "state/telegram-gateway-offset.txt"
    offset.write_text("1\n")
    Path(env["GATEWAY_LOG"]).touch()
    assert poll(gateway, prompt="hello", enabled=False) == []
    assert offset.read_text() == "1\n"
    assert not Path(env["CLAUDE_LOG"]).exists()
    assert "302" in (root / "state/telegram-gateway.log").read_text()


def test_send_redirect(gateway):
    root, _, _, env = gateway
    env["SEND_STATUS"] = "302"
    poll(gateway, prompt="hello", enabled=False)
    assert "tg_send failed: HTTP 302" in (root / "state/telegram-gateway.log").read_text()


def test_external_token(gateway, tmp_path):
    env = gateway[3]
    env.pop("TELEGRAM_BOT_TOKEN")
    credentials = tmp_path / "credentials"
    credentials.touch(mode=0o600)
    credentials.write_text("TELEGRAM_BOT_TOKEN=123:external\n")
    env["UJ_SECRETS_FILE"] = str(credentials)
    result = run(gateway, "telegram-gateway-poll.sh")
    assert result.returncode == 0
    assert "123:external/getUpdates" in (tmp_path / "calls").read_text()


@pytest.mark.parametrize("case", [
    "missing", "directory", "link", "group", "world",
    "parent-group", "parent-world", "parent-link", "parent-owner",
])
def test_invalid_credentials_with_inherited_token(gateway, tmp_path, case):
    root, _, _, env = gateway
    path = tmp_path / "credentials"
    if case.startswith("parent-"):
        parent = tmp_path / "private"
        parent.mkdir(mode=0o700)
        path = parent / "credentials"
        path.touch(mode=0o600)
        if case == "parent-link":
            alias = tmp_path / "alias"
            alias.symlink_to(parent)
            path = alias / "credentials"
        elif case == "parent-owner":
            parent.chmod(0o755)
            if os.geteuid() != 0:
                pytest.skip("Changing directory ownership requires root")
            os.chown(parent, 1, -1)
        else:
            parent.chmod(0o720 if case == "parent-group" else 0o702)
    elif case == "directory":
        path.mkdir()
    elif case == "link":
        target = tmp_path / "original"
        target.touch(mode=0o600)
        path.symlink_to(target)
    elif case != "missing":
        path.touch()
        path.chmod(0o620 if case == "group" else 0o602)
    env["UJ_SECRETS_FILE"] = str(path)
    offset = root / "state/telegram-gateway-offset.txt"
    offset.write_text("17\n")
    assert run(gateway, "telegram-gateway-poll.sh").returncode == 1
    assert not (tmp_path / "calls").exists()
    assert offset.read_text() == "17\n"
    line, = (root / "state/telegram-gateway.log").read_text().splitlines()
    assert "UJ_SECRETS_FILE" in line


@pytest.mark.parametrize("value", ["relative", ""])
def test_ignored_state_dir(gateway, tmp_path, value):
    gateway[3]["UJ_STATE_DIR"] = value
    assert run(gateway, "telegram-gateway-poll.sh").returncode == 0
    assert "/getUpdates" in (tmp_path / "calls").read_text()


def test_missing_credentials(gateway, tmp_path):
    env = gateway[3]
    env.pop("TELEGRAM_BOT_TOKEN")
    assert run(gateway, "telegram-gateway-poll.sh").returncode == 0
    assert not (tmp_path / "calls").exists()
    assert "Missing TELEGRAM" in (gateway[0] / "state/telegram-gateway.log").read_text()


@pytest.mark.parametrize("case", [
    "secrets", "relative", "missing", "file", "equal", "inside", "parent", "link",
])
def test_invalid_paths(gateway, tmp_path, case):
    root, _, clone, env = gateway
    link = tmp_path / "link"
    link.symlink_to(clone)
    key = "UJ_SECRETS_FILE" if case == "secrets" else "QF_TELEGRAM_WORK_ROOT"
    env[key] = str({
        "secrets": "relative", "relative": "agent",
        "missing": tmp_path / "missing", "file": tmp_path / "bin/curl",
        "equal": root, "inside": root / "state", "parent": tmp_path, "link": link,
    }[case])
    offset = root / "state/telegram-gateway-offset.txt"
    offset.write_text("17\n")
    result = run(gateway, "telegram-gateway-poll.sh")
    assert result.returncode == 1
    assert not (tmp_path / "calls").exists()
    assert offset.read_text() == "17\n"
    line, = (root / "state/telegram-gateway.log").read_text().splitlines()
    assert key in line


@pytest.mark.parametrize("cwd", [".", ""])
def test_restricted_agent_without_cwd_refused(gateway, cwd):
    # A restricted agent whose cwd resolves against the work root has nowhere to run
    # when no work root is set: refuse, never run claude in the gateway's own cwd.
    root, _, _, env = gateway
    (root / "config/telegram-agents.toml").write_text(
        '[[agents]]\nname = "rel"\nprefix = "/rel"\n'
        f'cwd = "{cwd}"\nsystem_prompt = "restricted"\n\n'
        '[[agents]]\nname = "default"\nprefix = ""\ncwd = "/tmp"\nsystem_prompt = "restricted"\n')
    reply, = poll(gateway, prompt="/rel hello", enabled=False)
    assert not Path(env["CLAUDE_LOG"]).exists()
    assert "disabled" in reply
    assert (root / "state/telegram-gateway-offset.txt").read_text().strip() == "2"


@pytest.mark.parametrize("value", [None, ""])
@pytest.mark.parametrize("prompt", ["/work hello", "promote abcdef", "promote abcdef project"])
def test_work_disabled(gateway, value, prompt):
    root, _, _, env = gateway
    if value is not None:
        env["QF_TELEGRAM_WORK_ROOT"] = value
    reply, = poll(gateway, prompt=prompt, enabled=False)
    assert not Path(env["CLAUDE_LOG"]).exists()
    assert "disabled" in reply
    assert (root / "state/telegram-gateway-offset.txt").read_text().strip() == "2"
    assert "QF_TELEGRAM_WORK_ROOT" in (root / "state/telegram-gateway.log").read_text()


@pytest.mark.parametrize("target", ["work", "default"])
def test_agent_cwd(gateway, target):
    root, _, _, env = gateway
    # The spool fixture reserves "agent" for drainer-specific environment checks.
    work = root.parent / "inline"
    work.mkdir()
    if target == "work":
        env["QF_TELEGRAM_WORK_ROOT"] = str(work)
    poll(gateway, prompt="hello" if target == "default" else "/work hello", enabled=False)
    expected = {"work": work, "default": Path("/tmp")}
    assert Path(env["CLAUDE_LOG"]).read_text().split("\0")[0] == str(expected[target])


@pytest.mark.parametrize("cwd", ["/elsewhere", ".."])
def test_refuse_elevated_cwd(gateway, tmp_path, cwd):
    root, _, clone, env = gateway
    env["QF_TELEGRAM_WORK_ROOT"] = str(clone)
    config = root / "config/telegram-agents.toml"
    config.write_text(config.read_text().replace('= "."', f'= "{cwd}"'))
    offset = root / "state/telegram-gateway-offset.txt"
    offset.write_bytes(b"17\n")
    Path(env["UPDATES_FILE"]).write_text(json.dumps({"ok": True, "result": [{
        "update_id": 17, "message": {"message_id": 1, "text": "/work hello",
                                     "chat": {"id": int(env["TELEGRAM_CHAT_ID"])}},
    }]}))
    result = run(gateway, "telegram-gateway-poll.sh")
    assert offset.read_bytes() == b"17\n"
    assert result.returncode == 1
    assert not (tmp_path / "calls").exists()
    assert not Path(env["CLAUDE_LOG"]).exists()
    line, = (root / "state/telegram-gateway.log").read_text().splitlines()
    assert "Refusing elevated" in line


@pytest.mark.parametrize("scope,folder", [("global", "global-skills"), ("project", "skills")])
def test_promote_symlink(gateway, scope, folder):
    root, _, clone, env = gateway
    env["QF_TELEGRAM_WORK_ROOT"] = str(clone)
    (root / folder).mkdir()
    (clone / folder).symlink_to(root / folder)
    draft = root / "state/skill-drafts/abcdef-skill-draft.md"
    draft.parent.mkdir()
    draft.write_text("---\nname: sample\n---\nHello\n")
    poll(gateway, prompt=f"promote abcdef {scope}", enabled=False)
    assert not list((root / folder).iterdir())
    assert draft.exists()


@pytest.mark.parametrize("scope,folder", [("global", "global-skills"), ("project", "skills")])
def test_promote(gateway, scope, folder):
    root, _, clone, env = gateway
    env["QF_TELEGRAM_WORK_ROOT"] = str(clone)
    draft = root / "state/skill-drafts/abcdef-skill-draft.md"
    draft.parent.mkdir()
    content = "---\nname: sample\n---\nHello\n"
    draft.write_text(content)
    poll(gateway, prompt=f"promote abcdef {scope}", enabled=False)
    assert (clone / folder / "sample/SKILL.md").read_text() == content
    assert not (root / folder).exists()
