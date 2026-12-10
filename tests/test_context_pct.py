import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
EVENT = {
    "session_id": "test-session",
    "transcript_path": "unused.jsonl",
    "context_window": {
        "used_percentage": 42.5,
        "context_window_size": 200000,
        "total_input_tokens": 85000,
    },
}


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "refinery checkout"
    shutil.copytree(ROOT / "scripts/context_pct", root / "scripts/context_pct")
    shutil.copy2(ROOT / "scripts/refinery-doctor.sh", root / "scripts")
    (root / "config").mkdir()
    shutil.copy2(ROOT / "config/context-pct.json", root / "config")
    return root


def run(checkout, script, payload="", args=(), env=None):
    result = subprocess.run(
        [sys.executable, checkout / "scripts/context_pct" / script, *args],
        input=payload, text=True, capture_output=True, check=True,
        cwd=checkout.parent, env=env,
    )
    assert not result.stderr
    return result.stdout


def sample_path(checkout):
    return checkout / "state/context-pct/test-session.json"


def write_sample(checkout, pct, ts):
    path = sample_path(checkout)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"pct": pct, "window": 200000, "input_tokens": 85000, "ts": ts}))


def prompt(checkout):
    return run(checkout, "prompt_hook.py", json.dumps({"session_id": EVENT["session_id"]}))


def test_statusline_records_sample(checkout):
    before = time.time()
    assert run(checkout, "statusline.py", json.dumps(EVENT)) == "ctx 42%\n"
    sample = json.loads(sample_path(checkout).read_text())
    assert before <= sample.pop("ts") <= time.time()
    assert sample == {"pct": 42.5, "window": 200000, "input_tokens": 85000}
    assert list(sample_path(checkout).parent.iterdir()) == [sample_path(checkout)]


@pytest.mark.parametrize("payload", ["", "{", "[]", "{}", json.dumps({
    **EVENT, "session_id": "../escape",
})])
def test_invalid_input_is_silent(checkout, payload):
    assert run(checkout, "statusline.py", payload) == ""
    assert run(checkout, "prompt_hook.py", payload) == ""
    assert not (checkout / "state").exists()


@pytest.mark.parametrize(("pct", "ends_session"), [(69.9, False), (70, True), (88, True)])
def test_prompt_context(checkout, pct, ends_session):
    write_sample(checkout, pct, time.time())
    output = json.loads(prompt(checkout))["hookSpecificOutput"]
    assert output["hookEventName"] == "UserPromptSubmit"
    context = output["additionalContext"]
    assert context.startswith(f"context {int(pct)}%\n")
    assert f"Start your reply with `context {int(pct)}%`." in context
    handoff = (
        f"Context is at {int(pct)}%: finish the current step, run the session-end-checklist skill, "
        "write the next-session handoff into state/agent-chat/BACKLOG.md, and give William the restart line."
    )
    assert (handoff in context) == ends_session


def test_config_controls_paths_and_threshold(checkout):
    config_path = checkout / "config/context-pct.json"
    config = json.loads(config_path.read_text())
    config.update(threshold_pct=40, state_dir="state/custom", handoff_path="state/custom/handoff.md")
    config_path.write_text(json.dumps(config))
    run(checkout, "statusline.py", json.dumps(EVENT))
    assert (checkout / "state/custom/test-session.json").is_file()
    assert "write the next-session handoff into state/custom/handoff.md" in prompt(checkout)


def test_stale_sample_is_silent(checkout):
    write_sample(checkout, 90, time.time() - 600)
    assert prompt(checkout) == ""


def test_missing_sample_is_silent(checkout):
    assert prompt(checkout) == ""


RESET = 1_900_000_000  # a fixed epoch second; times below are rendered in the test's local zone


def test_statusline_records_usage_windows(checkout):
    event = {**EVENT, "rate_limits": {
        "five_hour": {"used_percentage": 91.5, "resets_at": RESET},
        "seven_day": {"used_percentage": "bad", "resets_at": RESET},  # a malformed window is dropped alone
    }}
    assert run(checkout, "statusline.py", json.dumps(event)) == "ctx 42%\n"
    sample = json.loads(sample_path(checkout).read_text())
    assert sample["pct"] == 42.5
    assert sample["usage"] == {"five_hour": {"pct": 91.5, "resets_at": RESET}}


@pytest.mark.parametrize("rate_limits", [None, "x", {}, {"five_hour": {"used_percentage": 50}}])
def test_statusline_without_usable_rate_limits_writes_old_sample(checkout, rate_limits):
    event = dict(EVENT) if rate_limits is None else {**EVENT, "rate_limits": rate_limits}
    run(checkout, "statusline.py", json.dumps(event))
    assert "usage" not in json.loads(sample_path(checkout).read_text())


def write_usage_sample(checkout, usage):
    write_sample(checkout, 30, time.time())
    path = sample_path(checkout)
    path.write_text(json.dumps({**json.loads(path.read_text()), "usage": usage}))


def test_prompt_reports_usage_below_threshold(checkout):
    write_usage_sample(checkout, {"five_hour": {"pct": 40, "resets_at": RESET},
                                  "seven_day": {"pct": 60, "resets_at": RESET}})
    context = json.loads(prompt(checkout))["hookSpecificOutput"]["additionalContext"]
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(RESET))
    assert f"Claude usage: 5h 40% (resets {stamp}), 7d 60% (resets {stamp})." in context
    assert "near its limit" not in context
    assert context.startswith("context 30%\n")


@pytest.mark.parametrize(("usage", "label"), [
    ({"five_hour": {"pct": 90, "resets_at": RESET}}, "5h"),
    ({"five_hour": {"pct": 10, "resets_at": RESET}, "seven_day": {"pct": 97, "resets_at": RESET + 3600}}, "7d"),
])
def test_prompt_tells_session_to_pause_and_self_wake(checkout, usage, label):
    write_usage_sample(checkout, usage)
    context = json.loads(prompt(checkout))["hookSpecificOutput"]["additionalContext"]
    reset = max(window["resets_at"] for window in usage.values() if window["pct"] >= 90)
    wake = time.localtime(reset + 120)
    assert f"Claude {label} usage is near its limit" in context
    assert f'cron "{wake.tm_min} {wake.tm_hour} {wake.tm_mday} {wake.tm_mon} *"' in context
    assert "Usage is back: read your handoff FRESH START" in context


def test_bad_usage_keeps_the_context_line(checkout):
    write_usage_sample(checkout, {"five_hour": {"pct": "nope", "resets_at": RESET}})
    context = json.loads(prompt(checkout))["hookSpecificOutput"]["additionalContext"]
    assert context.startswith("context 30%\n") and "Claude usage" not in context


@pytest.mark.parametrize("has_previous", [False, True])
def test_doctor_deploys_and_preserves_settings(checkout, tmp_path, has_previous):
    claude_home = tmp_path / "fake claude home"
    claude_home.mkdir()
    env = {**os.environ, "CLAUDE_HOME": str(claude_home)}
    settings_path = claude_home / "settings.json"
    existing_hook = {"hooks": [{"type": "command", "command": "true"}]}
    original = {"hooks": {"UserPromptSubmit": [existing_hook]}, "env": {"KEEP": "yes"}}
    if has_previous:
        original["statusLine"] = {
            "type": "command",
            "command": "python3 -c 'import json, sys; print(json.load(sys.stdin)[\"session_id\"])'",
            "padding": 2,
        }
    settings_path.write_text(json.dumps(original))
    doctor = ["bash", checkout / "scripts/refinery-doctor.sh", "--check", "context-pct"]
    assert subprocess.run(doctor, env=env, capture_output=True).returncode == 1
    assert json.loads(settings_path.read_text()) == original
    assert subprocess.run([*doctor, "--fix"], env=env, capture_output=True).returncode == 1
    subprocess.run(doctor, env=env, capture_output=True, check=True)

    settings = json.loads(settings_path.read_text())
    run(checkout, "install_settings.py", args=("install",), env=env)
    assert json.loads(settings_path.read_text()) == settings
    assert settings["env"] == original["env"]
    hooks = settings["hooks"]["UserPromptSubmit"]
    assert len(hooks) == 2 and hooks[0] == existing_hook
    status = subprocess.run(
        settings["statusLine"]["command"], shell=True, input=json.dumps(EVENT),
        text=True, capture_output=True, check=True,
    )
    assert status.stdout == ("test-session | ctx 42%\n" if has_previous else "ctx 42%\n")
    if has_previous:
        assert settings["statusLine"]["padding"] == 2
    output = subprocess.run(
        hooks[1]["hooks"][0]["command"], shell=True, input=json.dumps(EVENT),
        text=True, capture_output=True, check=True,
    )
    assert "context 42%" in output.stdout
    run(checkout, "install_settings.py", args=("uninstall",), env=env)
    assert json.loads(settings_path.read_text()) == original
