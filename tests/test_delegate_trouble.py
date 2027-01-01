"""Tests for hooks/discipline/delegate-trouble.sh (PostToolUse on delegate tools; --recovered
on UserPromptSubmit).

Each case pipes a real hook payload into the script. UNCLE_J_PROJ_ROOT points the log at a
temp tree, so nothing touches the live state/ directory.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
HOOK = _REPO / "hooks" / "discipline" / "delegate-trouble.sh"

# The shape Claude Code passes for an MCP result, seen in a spore transcript on 2026-11-29.
CODEX_LIMIT = [{"type": "text", "text": json.dumps({
    "ok": False, "error": "quota exhausted", "model": "codex-default",
    "detail": "Codex usage limit; skipped until 2026-11-29T16:04:11+00:00"}, indent=2)}]


@pytest.fixture
def root(tmp_path):
    (tmp_path / "Uncle-J-s-Refinery" / "state").mkdir(parents=True)
    return tmp_path


def state(root):
    return root / "Uncle-J-s-Refinery" / "state"


def run(root, payload, *args, cwd=None):
    payload = {"session_id": "s1", "cwd": str(cwd or root), **payload}
    return subprocess.run(["bash", str(HOOK), *args], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=20,
                          env={"PATH": "/usr/bin:/bin", "UNCLE_J_PROJ_ROOT": str(root)})


def context(proc):
    assert proc.returncode == 0, proc.stderr
    if not proc.stdout.strip():
        return None
    return json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]


def logged(root):
    p = state(root) / "delegate-trouble.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def test_backend_failure_in_content_blocks_is_logged_and_reported(root):
    ctx = context(run(root, {"tool_name": "mcp__delegate__ask_codex", "tool_response": CODEX_LIMIT}))
    assert "Report it to the Refinery session" in ctx and "quota exhausted" in ctx
    [rec] = logged(root)
    assert rec["kind"] == "backend" and rec["backend"] == "codex" and rec["error"] == "quota exhausted"
    assert rec["model"] == "codex-default"
    assert rec["session"] == "s1" and "prompt" not in rec


def test_raw_object_result_is_read_too(root):
    resp = {"error": "backend_unreachable", "detail": "http://127.0.0.1:8090: [Errno 111] Connection refused"}
    ctx = context(run(root, {"tool_name": "mcp__ask_local__summarize_local", "tool_response": resp}))
    assert "backend_unreachable" in ctx
    assert logged(root)[0]["backend"] == "ask_local"


def test_success_is_silent_and_unlogged(root):
    ok = [{"type": "text", "text": json.dumps({"ok": True, "response": "PONG"})}]
    assert context(run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": ok})) is None
    assert logged(root) == []


def test_caller_error_says_fix_the_call(root):
    resp = [{"type": "text", "text": json.dumps({"ok": False, "error": "brief_lint", "problems": ["no check"]})}]
    ctx = context(run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": resp}))
    assert "fix it" in ctx and "Refinery session" not in ctx
    assert logged(root)[0]["kind"] == "caller"


def test_paced_agy_is_expected_not_trouble(root):
    # William 11-30: agy runs at a human pace on purpose; a paced call isn't a fault to report.
    resp = [{"type": "text", "text": json.dumps({"ok": False, "error": "agy_paced", "retry_after": 42,
                                                  "reason": "agy hourly start cap reached"})}]
    ctx = context(run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": resp}))
    assert "ask_codex" in ctx and "Refinery session" not in ctx
    assert logged(root)[0]["kind"] == "paced"


# The wording comes from the files that write it, so a reworded error can't turn back into "report this".
OWN_MISTAKES = [
    ("cwd_missing", "scripts/ask_agy.py", '"error": "cwd_missing"'),
    ("local model cannot read files or edit", "scripts/delegate/server.py", '_LOCAL_CANNOT = "local model cannot read files or edit"'),
    ("agy used more than 45 tool steps; stopped. Ask a narrower question.", "scripts/ask_agy.py",
     'f"agy used more than {max_tool_steps} tool steps; stopped. Ask a narrower question."'),
]


@pytest.mark.parametrize("error, source, written", OWN_MISTAKES, ids=lambda v: v[:12])
def test_a_wrong_call_is_not_reported_as_a_broken_backend(root, error, source, written):
    assert written in (Path(__file__).resolve().parents[1] / source).read_text(encoding="utf-8")
    ctx = context(run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": {"ok": False, "error": error}}))
    assert "fix it" in ctx and "Refinery session" not in ctx
    assert logged(root)[0]["kind"] == "caller"


def test_too_large_is_the_callers_to_fix(root):
    resp = {"error": "too_large", "chunks": 20, "detail": "Input would take 20 chunks (limit 12)."}
    ctx = context(run(root, {"tool_name": "mcp__ask_local__summarize_local", "tool_response": resp}))
    assert "fix it" in ctx and "Refinery session" not in ctx
    assert logged(root)[0]["kind"] == "caller"


def test_inside_the_refinery_it_says_fix_the_cause(root):
    repo = root / "Uncle-J-s-Refinery"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    ctx = context(run(root, {"tool_name": "mcp__delegate__ask_codex", "tool_response": CODEX_LIMIT}, cwd=repo))
    assert "owns the delegate wrapper" in ctx


def test_detail_is_truncated(root):
    resp = {"error": "status ERROR", "detail": "x" * 5000}
    run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": resp})
    assert len(logged(root)[0]["detail"]) == 200


@pytest.mark.parametrize("payload", ["not json", "{}", '{"tool_response": null}'])
def test_malformed_payload_passes_silently(root, payload):
    p = subprocess.run(["bash", str(HOOK)], input=payload, capture_output=True, text=True, timeout=20,
                       env={"PATH": "/usr/bin:/bin", "UNCLE_J_PROJ_ROOT": str(root)})
    assert p.returncode == 0 and p.stdout == ""


def _recovered(root):
    return context(run(root, {"prompt": "next"}, "--recovered"))


def _delegate_log(root, *rows):
    (state(root) / "delegate.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_failure_without_model_recovers_at_backend_level_once(root):
    run(root, {"tool_name": "mcp__delegate__ask_agy",
               "tool_response": {"ok": False, "error": "status ERROR", "detail": "authentication failed"}})
    [failure] = logged(root)
    assert "model" not in failure
    fail_ts = failure["ts"]
    _delegate_log(root, {"ts": fail_ts + 60, "backend": "agy", "model": "m", "ok": True})
    ctx = _recovered(root)
    assert ctx and "agy is working again" in ctx
    assert _recovered(root) is None          # once per failure


def test_no_note_when_nothing_else_answered(root):
    # Review 11-30: jq prints an empty fallback line, which read as "answered on fallback model(s)  since".
    run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": {
        "ok": False, "error": "status ERROR", "detail": "Individual quota reached", "model": "argon"}})
    f = logged(root)[0]["ts"]
    _delegate_log(root, {"ts": f + 60, "backend": "agy", "model": "argon", "ok": False},
                  {"ts": f + 70, "backend": "agy", "model": "flash", "ok": False})
    assert _recovered(root) is None


def test_agy_fallback_is_announced_once_before_pinned_model_recovers(root):
    argon = "gemini-4-argon-high"
    flash = "gemini-flash"
    run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": {
        "ok": False, "error": "status ERROR", "detail": "Individual quota reached", "model": argon,
    }})
    [failure] = logged(root)
    assert failure["model"] == argon
    f = failure["ts"]
    flash_success = {"ts": f + 60, "backend": "agy", "model": flash, "ok": True}
    _delegate_log(root, flash_success, {**flash_success, "ts": f + 70})
    failed_at = time.strftime("%H:%M", time.localtime(f))
    ctx = _recovered(root)
    assert (
        f"agy answered on fallback model(s) {flash} since your {argon} failure at {failed_at}, "
        f"but {argon} hasn't succeeded yet; keep pinned work elsewhere."
    ) in ctx
    assert "working again" not in ctx
    assert _recovered(root) is None

    argon_success = {"ts": f + 120, "backend": "agy", "model": argon, "ok": True}
    _delegate_log(root, flash_success, argon_success, {**flash_success, "ts": f + 180, "ok": False})
    assert f"agy ({argon}) is working again" in _recovered(root)
    assert _recovered(root) is None


def test_model_recovery_requires_latest_matching_call_and_groups_failures(root):
    for model in ("a", "b"):
        run(root, {"tool_name": "mcp__delegate__ask_agy",
                   "tool_response": {"error": "status ERROR", "model": model}})
    f = max(failure["ts"] for failure in logged(root))
    _delegate_log(root, {"ts": f + 10, "backend": "agy", "model": "a", "ok": True},
                  {"ts": f + 20, "backend": "agy", "model": "a", "ok": False},
                  {"ts": f + 30, "backend": "agy", "model": "b", "ok": True})
    ctx = _recovered(root)
    assert "agy (b) is working again" in ctx
    assert "agy (a) is working again" not in ctx


def test_no_recovery_without_a_later_success(root):
    run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": {"error": "status ERROR"}})
    fail_ts = logged(root)[0]["ts"]
    _delegate_log(root, {"ts": fail_ts - 60, "backend": "agy", "ok": True},
                  {"ts": fail_ts + 60, "backend": "agy", "ok": False})
    assert _recovered(root) is None


def test_recovery_ignores_other_sessions_and_old_failures(root):
    old = time.time() - 2 * 86400
    (state(root) / "delegate-trouble.jsonl").write_text(
        json.dumps({"ts": old, "backend": "agy", "kind": "backend", "session": "s1"}) + "\n"
        + json.dumps({"ts": time.time(), "backend": "agy", "kind": "backend", "session": "other"}) + "\n")
    _delegate_log(root, {"ts": time.time() + 1, "backend": "agy", "ok": True})
    assert _recovered(root) is None


def test_recovery_ignores_caller_errors(root):
    run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": {"error": "brief_lint"}})
    _delegate_log(root, {"ts": time.time() + 60, "backend": "agy", "ok": True})
    assert _recovered(root) is None


# Cases from agy's review, 2026-11-29.

@pytest.mark.parametrize("resp", [
    {"ok": True, "response": json.dumps({"error": "not found"})},          # a quoted response
    {"model": "qwen", "data": {"error": "timeout"}},                         # extract_local data
    [{"type": "text", "text": json.dumps({"ok": True, "skipped": [{"error": "x"}]})}],
])
def test_nested_error_in_a_good_result_is_not_a_failure(root, resp):
    assert context(run(root, {"tool_name": "mcp__ask_local__extract_local", "tool_response": resp})) is None
    assert logged(root) == []


def test_recovery_needs_the_latest_call_to_succeed(root):
    run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": {"error": "status ERROR"}})
    f = logged(root)[0]["ts"]
    _delegate_log(root, {"ts": f + 10, "backend": "agy", "ok": True},
                  {"ts": f + 20, "backend": "agy", "ok": False})
    assert _recovered(root) is None


def test_a_success_just_before_the_failure_is_not_recovery(root):
    run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": {"error": "status ERROR"}})
    f = logged(root)[0]["ts"]
    _delegate_log(root, {"ts": f - 0.3, "backend": "agy", "ok": True})
    assert _recovered(root) is None


def test_video_recovery_is_not_announced_by_an_image_success(root):
    run(root, {"tool_name": "mcp__delegate__make_video", "tool_response": {"error": "ComfyUI down"}})
    f = logged(root)[0]["ts"]
    assert logged(root)[0]["backend"] == "video"
    _delegate_log(root, {"ts": f + 5, "backend": "image", "ok": True})
    assert _recovered(root) is None
    _delegate_log(root, {"ts": f + 5, "backend": "video", "ok": True})
    assert "video is working again" in _recovered(root)


def test_ask_local_recovery_reads_its_own_log(root):
    run(root, {"tool_name": "mcp__ask_local__ask_local", "tool_response": {"error": "backend_unreachable"}})
    later = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 60))
    (state(root) / "ask_local.jsonl").write_text(json.dumps({"ts": later, "tool": "ask", "ok": True}) + "\n")
    assert "ask_local is working again" in _recovered(root)


def test_malformed_log_lines_are_skipped(root):
    run(root, {"tool_name": "mcp__delegate__ask_agy", "tool_response": {"error": "status ERROR"}})
    f = logged(root)[0]["ts"]
    with open(state(root) / "delegate-trouble.jsonl", "a") as fh:
        fh.write("{not json\n")
    (state(root) / "delegate.jsonl").write_text("garbage\n" + json.dumps({"ts": f + 5, "backend": "agy", "ok": True}) + "\n")
    assert "agy is working again" in _recovered(root)


def test_script_parses():
    assert subprocess.run(["bash", "-n", str(HOOK)]).returncode == 0
