"""scripts/tool_pick_gate.py: a reply recommending unscanned tools gets one forced retry."""
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "tool_pick_gate.py"
_spec = importlib.util.spec_from_file_location("tool_pick_gate", SCRIPT)
tpg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tpg)

MISS = ("My recommendation: don't force Codex onto Heretic. Run a different agent tool that "
        "talks to `:8090/v1/chat/completions` directly and loads MCP servers: opencode or Goose.")


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("ALT_SCAN_STATE", str(tmp_path / "scans"))
    monkeypatch.setattr(tpg, "LOG", tmp_path / "tpg.jsonl")
    # Own word list: CI images have no /usr/share/dict/words, and the gate treats every
    # word as a possible tool name without one (3 false-hit cases failed on Gitea CI 11-30).
    words = tmp_path / "words"
    words.write_text("router\nswitch\nignored\ntool\n")
    monkeypatch.setenv("TOOL_PICK_DICT", str(words))
    monkeypatch.setattr(tpg, "_DICT_PATH", words)
    monkeypatch.setattr(tpg, "_dict_cache", None)
    for var in ("TOOL_PICK_GATE", "CLAUDE_CODE_ENTRYPOINT"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


def _scan(tmp_path, covers, age_s=0.0):
    d = tmp_path / "scans"
    d.mkdir(exist_ok=True)
    with (d / "scans.jsonl").open("a") as f:
        f.write(json.dumps({"ts": time.time() - age_s, "subject": "x", "covers": covers}) + "\n")


def test_the_real_miss_fires():
    names = tpg.picked_names(MISS)
    assert {"opencode", "Goose"} <= set(names)
    assert not {"Codex", "Heretic"} & set(names)


@pytest.mark.parametrize("text", [
    "I'd use jcodemunch's `search_symbols` tool for that.",                    # installed stack
    "opencode failed to start because the server was down.",                  # mention, no pick
    "```\nRun a different agent tool: opencode or Goose.\n```",               # code block
    "> Run a different agent tool: opencode or Goose.",                       # blockquote
    "Try the `scripts/heretic.sh` tool with `--fit-target` on `:8090`.",      # paths/flags/ports
    "**My recommendation:** use the router or switch tool you already have.",  # label + plain words
    "**Backup worth testing:** the same tool again.",                          # phrase in bold
    "**Ignored** — I'd try the tool later.",                                   # bold dictionary word
    "**Ignored.** I'd try the tool later.",                                    # ... with a period
    '| "Turn off" (suggested apps) | Obeyed | **Ignored.** Enterprise only |', # bench 2026-11-30: table row
    "I don't recommend the **opencode** agent here.",                          # advice against (Codex review)
])
def test_no_false_hit(text):
    assert tpg.picked_names(text) == []


def test_bold_product_name_fires():
    assert tpg.picked_names("I'd switch to **Qwen Code** as the backup agent.") == ["Qwen Code"]


def test_recent_scan_covering_the_names_passes(_env):
    _scan(_env, ["opencode", "goose"])
    assert tpg.decide({"last_assistant_message": MISS}) is None


def test_no_scan_blocks_and_names_them():
    v = tpg.decide({"last_assistant_message": MISS})
    assert v["decision"] == "block" and "opencode" in v["reason"] and "Goose" in v["reason"]


def test_stale_scan_does_not_pass(_env):
    _scan(_env, ["opencode", "goose"], age_s=(tpg.SCAN_HOURS + 1) * 3600)
    assert tpg.decide({"last_assistant_message": MISS})["decision"] == "block"


def test_scan_covering_only_one_name_still_blocks_on_the_other(_env):
    _scan(_env, ["opencode"])
    v = tpg.decide({"last_assistant_message": MISS})
    assert "Goose" in v["reason"] and "opencode" not in v["reason"].split(":")[1].split(".")[0]


def test_kill_switches(monkeypatch):
    assert tpg.decide({"last_assistant_message": MISS, "stop_hook_active": True}) is None
    monkeypatch.setenv("TOOL_PICK_GATE", "off")
    assert tpg.decide({"last_assistant_message": MISS}) is None
    monkeypatch.delenv("TOOL_PICK_GATE")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "sdk-py")
    assert tpg.decide({"last_assistant_message": MISS}) is None


def test_replay_reads_the_whole_turn(tmp_path):
    t = tmp_path / "t.jsonl"
    rows = [
        {"type": "user", "message": {"role": "user", "content": "what about my local llm?"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": MISS}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Checked: nothing to correct."}]}},
        {"type": "user", "message": {"role": "user", "content": "these are top candidates?"}},
    ]
    t.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    r = tpg.replay([str(t)])
    assert r["fired"] == 1 and "opencode" in r["samples"][0]["names"]


def test_hook_fails_open_on_bad_input_and_blocks_as_a_process(_env):
    run = lambda s: subprocess.run([sys.executable, str(SCRIPT)], input=s, capture_output=True,
                                   text=True, timeout=30,
                                   env={"ALT_SCAN_STATE": str(_env / "scans"), "PATH": "/usr/bin:/bin",
                                        "TOOL_PICK_GATE_LOG": str(_env / "log.jsonl")})
    r = run("not json")
    assert r.returncode == 0 and r.stdout == ""
    r = run(json.dumps({"last_assistant_message": MISS}))
    assert r.returncode == 0 and json.loads(r.stdout)["decision"] == "block"
