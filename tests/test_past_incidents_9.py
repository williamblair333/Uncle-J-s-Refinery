"""Regression tests for past incidents, round 9."""
import importlib.util
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


# HANDOFF: "2026-09-20 — 7 draft briefs written, 4 gates pass, 3 real defects found"
# Cause: `verify.run` ended with `> file; echo hours computed` while `expect: stdout_contains: "hours computed"`
# passed even when the program printed usage text; `validate()` now refuses `run:` echoing an expected string.
def test_first_run_gate_refuses_run_echoing_expected_string():
    spec = importlib.util.spec_from_file_location(
        "first_run_gate_p9",
        REPO / "features" / "product-quality" / "first_run_gate.py",
    )
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)

    with pytest.raises(gate.GateError, match="echo"):
        gate.validate({
            "run": "tool.sh > out.txt; echo hours computed",
            "expect": [{"stdout_contains": "hours computed"}],
        })

    # Arguments to non-echo commands (e.g. a recipe named 7zip) must still be allowed.
    _, core, normalized, _ = gate.validate({
        "run": "just 7zip",
        "expect": [{"stdout_contains": "7zip"}],
    })
    assert core == "just 7zip"
    assert normalized == [{"kind": "stdout_contains", "value": "7zip"}]


# CHANGELOG: "2026-08-19 (later) — four false claims about memweave freshness corrected"
# Cause: CLAUDE.md §4 claimed memweave synced "at every session end (Stop-hook)", whereas the Stop hook
# only covers the stack repo and other projects wait for the nightly 02:30 cron.
def test_memweave_freshness_docs_state_stop_hook_covers_stack_repo_only():
    claude_md = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    mem_section = re.search(r"### 4\. Memory.*?(?=\n### |\Z)", claude_md, re.S)
    assert mem_section, "### 4. Memory section not found in CLAUDE.md"
    sec = " ".join(mem_section.group(0).split())

    assert "every session end" not in sec.lower()
    assert "nightly 02:30 cron covers every project" in sec
    assert "Stop hook covers only the stack repo" in sec


# CHANGELOG: "2026-07-19 — fix(routing): correct stack path in CLAUDE.md; make drift check Dreaming-Notes-aware"
# Cause: CLAUDE.md named a non-existent Windows `_stack_setup` path, and `check_claude_md_sync` compared
# whole-file sha256 so `## Dreaming Notes (auto-generated)` caused perpetual drift noise.
def test_routing_policy_names_stack_path_and_doctor_detects_policy_drift(tmp_path):
    claude_md = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    assert "/opt/proj/Uncle-J-s-Refinery" in claude_md
    assert "_stack_setup" not in claude_md

    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shim = repo / "scripts" / "refinery-doctor.sh"
    shim.write_bytes((REPO / "scripts" / "refinery-doctor.sh").read_bytes())

    dream_tail = "## Dreaming Notes (auto-generated)\n\n- note\n"
    (repo / "CLAUDE.md").write_text("# Policy\n\nNEW\n", encoding="utf-8")
    (home / ".claude" / "CLAUDE.md").write_text(f"# Policy\n\nOLD\n\n{dream_tail}", encoding="utf-8")

    env = {**os.environ, "HOME": str(home)}
    drift = subprocess.run(
        ["bash", str(shim), "--check", "claude-md-sync"],
        capture_output=True, text=True, env=env, timeout=30,
    )
    assert drift.returncode != 0
    assert "routing policy differs from repo" in drift.stderr

    (home / ".claude" / "CLAUDE.md").write_text(f"# Policy\n\nNEW\n\n{dream_tail}", encoding="utf-8")
    synced = subprocess.run(
        ["bash", str(shim), "--check", "claude-md-sync"],
        capture_output=True, text=True, env=env, timeout=30,
    )
    assert synced.returncode == 0, synced.stderr
    assert "in sync" in synced.stderr


# CHANGELOG: "2026-06-10 — fix: session-status-briefing dead code verification accuracy"
# Cause: `get_dead_code_v2` cannot track bash `source` calls, so sourced shell helpers were reported as
# dead code; step 6 now requires `check_references` verification before reporting candidates.
def test_session_status_briefing_verifies_dead_code_with_check_references():
    skill = (REPO / "global-skills" / "session-status-briefing" / "SKILL.md").read_text(encoding="utf-8")
    step6 = re.search(r"### 6\. Dead code candidates.*?(?=\n## )", skill, re.S)
    assert step6, "### 6. Dead code candidates section not found"
    body = step6.group(0)

    assert "get_dead_code_v2" in body
    assert "source " in body
    assert "check_references(" in body
    assert "is_referenced: false" in body


# HANDOFF: "2026-08-04 (session 7) — the upgrade landed; the gate that should have caught it did not"
# Cause: only commits matching a keyword were put up for review, and the breaking one said "stops riding every
# response". The whole log now reaches the reviewer, with the instruction to judge it when no keyword matched.
def test_auto_maintain_review_sees_a_breaking_commit_without_the_keyword():
    text = (REPO / "scripts" / "auto-maintain.sh").read_text(encoding="utf-8")
    block = re.search(r'^[ \t]*EVAL_PROMPT="The \$pkg package.*?say why in <reason>"$', text, re.S | re.M)
    assert block, "EVAL_PROMPT assignment not found in scripts/auto-maintain.sh"
    commit = "perf: digest stops riding every search_symbols response"
    env = {"PATH": os.environ["PATH"], "pkg": "jcodemunch-mcp", "RUN_ROOT": "/nonexistent", "old_sha": "a",
           "new_sha": "b", "breaking": "", "jcm_tools": "", "commits": commit}
    out = subprocess.run(["bash", "-uc", block.group(0) + '\nprintf "%s" "$EVAL_PROMPT"'],
                         capture_output=True, text=True, env=env, timeout=10)
    assert out.returncode == 0, out.stderr
    assert commit in out.stdout
    assert "KEYWORD HINT" not in out.stdout
    assert "Do this whether or not the keyword hint fired" in " ".join(out.stdout.split())
