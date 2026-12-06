from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys

from tests.test_qf_weekly_digest import write_log


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/self_check_outcomes.py"


def test_daily_counts_and_privacy(tmp_path):
    now = datetime(2026, 12, 5, 12)
    private = "CANARY_TRANSCRIPT_41a"
    projects = tmp_path / ".claude/projects" / private

    def entry(kind, content, when=now):
        return dict(type=kind, timestamp=when.isoformat(), cwd=private, sessionId=private,
                    message=dict(content=content))

    prompt = f"Self-check before stopping. {private}"
    old = now - timedelta(days=2)
    active = projects / f"{private}.jsonl"
    write_log(active, [
        entry("user", prompt),
        entry("assistant", [{"type": "tool_use", "input": {"text": private}}]),
        entry("assistant", [{"type": "text", "text": f"Checked: nothing to correct. {private}"}]),
        entry("user", [{"type": "text", "text": prompt}]),
        entry("assistant", f"I was wrong. {private}"),
        entry("user", prompt),
        entry("assistant", f"I ran the tests. {private}"),
        entry("user", prompt, old),
        entry("assistant", f"Correction: {private}"),
    ])
    stale = projects / "stale.jsonl"
    write_log(stale, [entry("user", prompt), entry("assistant", "Correction")])
    os.utime(active, (now.timestamp(), now.timestamp()))
    stale_time = (now - timedelta(days=36)).timestamp()
    os.utime(stale, (stale_time, stale_time))
    env = dict(os.environ, QF_RL_ROOT=str(tmp_path), QF_RL_HOME=str(tmp_path),
               QF_RL_NOW=str(now.timestamp()))
    output = tmp_path / "state/self-check-outcomes.jsonl"
    result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True,
                            env=env, timeout=15)
    assert result.returncode == 0, result.stderr
    today = dict(date="2026-12-05", prompts=3, nothing=1, corrections=1, unclear=1)
    assert [json.loads(line) for line in output.read_text().splitlines()] == [
        dict(date="2026-12-03", prompts=1, nothing=0, corrections=1, unclear=0), today,
    ]
    assert private not in output.read_text() + result.stdout + result.stderr
    result = subprocess.run([sys.executable, str(SCRIPT), "--days", "1"], capture_output=True,
                            text=True, env=env, timeout=15)
    assert result.returncode == 0, result.stderr
    assert json.loads(output.read_text()) == today
