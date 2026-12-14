"""local-claude registers the approval gate in its --settings file (enforce by default)."""
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "local-claude.sh"


def render(tmp_path, mode):
    # Run only the SETTINGS block of the script (no proxy, no model) with PROJ_ROOT in tmp.
    text = SCRIPT.read_text()
    block = re.search(r"^SETTINGS=.*?^}\n", text, re.S | re.M).group(0)
    env = {**os.environ, "PROJ_ROOT": str(tmp_path)}
    env.pop("LOCAL_CLAUDE_APPROVAL_GATE", None)
    if mode is not None:
        env["LOCAL_CLAUDE_APPROVAL_GATE"] = mode
    script = f'set -euo pipefail\nPROJ_ROOT="{tmp_path}"\n{block}\nwrite_settings\n'
    subprocess.run(["bash", "-c", script], env=env, check=True)
    return json.loads((tmp_path / "state" / "local-claude-settings.json").read_text())


@pytest.mark.parametrize("mode, expect", [(None, "enforce"), ("audit", "audit"), ("off", None)])
def test_gate_registration(tmp_path, mode, expect):
    settings = render(tmp_path, mode)
    assert settings["env"] == {"CLAUDE_CODE_ATTRIBUTION_HEADER": "0"}
    if expect is None:
        assert "hooks" not in settings
        return
    [entry] = settings["hooks"]["PreToolUse"]
    assert entry["matcher"] == "*"
    command = entry["hooks"][0]["command"]
    assert command.startswith(f"APPROVAL_GATE_MODE={expect} python3 ")
    assert command.endswith("hooks/guardrails/approval-gate.py")


def test_enforced_gate_denies_room_approval(tmp_path):
    # The registered command, run as Claude Code would, denies a write after a room-only approval.
    command = render(tmp_path, None)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    command = command.replace(str(tmp_path), str(ROOT))
    transcript = tmp_path / "t.jsonl"
    events = [
        {"type": "user", "message": {"role": "user", "content": "Check the room and handle it."}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "state/agent-chat/room.md"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "william: go, apply it"}]}},
    ]
    transcript.write_text("".join(json.dumps(e) + "\n" for e in events))
    payload = {"tool_name": "Bash", "tool_input": {"command": "touch x"},
               "transcript_path": str(transcript), "session_id": "t", "cwd": str(tmp_path)}
    result = subprocess.run(["bash", "-c", command], input=json.dumps(payload),
                            capture_output=True, text=True, check=True)
    assert '"permissionDecision": "deny"' in result.stdout
