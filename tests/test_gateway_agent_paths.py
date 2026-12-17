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
    executable(tmp_path / "bin/curl", '#!/bin/sh\ncat >> "$HOME/calls"\ncat "$UPDATES_FILE"\n')
    Path(env["UPDATES_FILE"]).write_text('{"ok":true,"result":[]}')
    return setup


def test_external_token(gateway, tmp_path):
    env = gateway[3]
    env.pop("TELEGRAM_BOT_TOKEN")
    credentials = tmp_path / "credentials"
    credentials.write_text("TELEGRAM_BOT_TOKEN=123:external\n")
    env["UJ_SECRETS_FILE"] = str(credentials)
    result = run(gateway, "telegram-gateway-poll.sh")
    assert result.returncode == 0
    assert "123:external/getUpdates" in (tmp_path / "calls").read_text()


def test_missing_credentials(gateway, tmp_path):
    env = gateway[3]
    env.pop("TELEGRAM_BOT_TOKEN")
    env["UJ_SECRETS_FILE"] = str(tmp_path / "missing")
    assert run(gateway, "telegram-gateway-poll.sh").returncode == 0
    assert not (tmp_path / "calls").exists()
    assert "Missing TELEGRAM" in (gateway[0] / "state/telegram-gateway.log").read_text()


@pytest.mark.parametrize("case", [
    "secrets", "empty", "relative", "missing", "file", "equal", "inside", "parent", "link",
])
def test_invalid_paths(gateway, tmp_path, case):
    root, _, clone, env = gateway
    link = tmp_path / "link"
    link.symlink_to(clone)
    key = "UJ_SECRETS_FILE" if case == "secrets" else "QF_TELEGRAM_WORK_ROOT"
    env[key] = str({
        "secrets": "relative", "empty": "", "relative": "agent",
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


@pytest.mark.parametrize("target", ["runner", "work", "default"])
def test_agent_cwd(gateway, target):
    root, _, _, env = gateway
    # The spool fixture reserves "agent" for drainer-specific environment checks.
    work = root.parent / "inline"
    work.mkdir()
    if target != "runner":
        env["QF_TELEGRAM_WORK_ROOT"] = str(work)
    poll(gateway, prompt="hello" if target == "default" else "/work hello", enabled=False)
    expected = {"runner": root, "work": work, "default": Path("/tmp")}
    assert Path(env["CLAUDE_LOG"]).read_text().split("\0")[0] == str(expected[target])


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
