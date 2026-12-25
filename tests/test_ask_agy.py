"""Tests for scripts/ask_agy.py and features/antigravity/apply_permissions.py.

A fake `agy` replays a stream-json transcript, so no network or quota is used. The event
shapes are copied from real agy 1.3.5 runs (2026-10-15)."""
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tests._bwrap import bwrap_unusable_reason

REPO = Path(__file__).parent.parent


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ask = load("ask_agy", "scripts/ask_agy.py")
perms = load("apply_permissions", "features/antigravity/apply_permissions.py")


@pytest.fixture(autouse=True)
def no_jail(monkeypatch):
    """These test output parsing with a fake agy; tests/test_agy_jail.py tests the jail."""
    monkeypatch.setattr(ask, "jailed", lambda cmd, cwd=None: cmd)
    monkeypatch.setattr(ask, "_sync_policy", lambda: None)


def test_missing_cwd_is_not_reported_as_missing_agy(tmp_path):
    agy = tmp_path / "agy"
    agy.write_text("#!/bin/sh\nexit 0\n")
    agy.chmod(0o755)
    out = ask.ask("hi", agy_bin=str(agy), cwd=str(tmp_path / "gone"))
    assert out["error"] == "cwd_missing" and str(tmp_path / "gone") in out["detail"]


@pytest.mark.parametrize("cmd,fix", [
    # .venv is not a .env file, and a relative path is inside the repo (review, 2026-10-30)
    (".venv/bin/python -m pytest", 'add "command(.venv/bin/python)"'),
    ("sed -n 1p scripts/foo.py", 'add "command(sed)"'),
    ("git stash", 'add "command(git stash)"'),
    ("cat /etc/passwd", "ask William"),
    ("cat stack.env", "ask William"),
    ("printenv", "ask William"),
    ("cat /opt/proj/x/README.md", 'add "command(cat)"'),
    ("git grep x", "command(git grep) is denied on purpose"),
    ("bash scripts/lint.sh", "command(bash) runs any script"),
    ("sh -c 'ls; rm x'", "command(sh) runs any script"),
    ("env FOO=1 make", "command(env) runs any script"),
    ('"bash" -c true', "command(bash) runs any script"),        # Codex review: quotes hid the launcher
    ("bash -c 'ls /tmp'", "ask William"),                       # outside /opt/proj still asks first
    ("bash -c 'cat stack.env'", "ask William"),
    ("bash -c 'unbalanced", "command(bash) runs any script"),  # shlex fails: plain split
])
def test_fix_cause_advice(cmd, fix):
    assert ask._compute_fix("RunCommand", cmd).startswith(fix)


@pytest.mark.parametrize("cmd", ["bash scripts/lint.sh", "zsh x.sh", "dash -c true", "'sh' x", "/bin/bash x",
                                 "bash -c 'ls /tmp'"])
def test_fix_cause_never_suggests_allowing_a_shell(cmd):
    # 11-30 (spore): the hint said add command(bash), which would let agy run any script.
    assert "to allow in" not in ask._compute_fix("RunCommand", cmd)


def test_fix_cause_unwraps_prefixes():
    hint = ask._compute_fix("run_command", 'nice -n 19 bats tests/x.bats -f "a b"')
    assert "command(bats)" in hint and "command(nice)" not in hint
    # bats runs any bash in the .bats file: point at a just recipe, never at the allow list (rhcsa-lab 12-11).
    assert "runs any script" in hint and "to allow in" not in hint

    assert "command(bats)" in ask._compute_fix("run_command", "timeout 60 nice -n 10 bats t.bats")

    launcher_hint = ask._compute_fix("run_command", "nice -n 19 bash scripts/anki.sh x")
    assert "runs any script" in launcher_hint and "just" in launcher_hint

    assert "git push" in ask._compute_fix("run_command", "ionice -c3 nice -n 19 git push")
    assert "command(bats)" in ask._compute_fix("run_command", "bats t.bats")
    assert "command(bats)" in ask._compute_fix("run_command", "FOO=1 bats t.bats")
    # A denied program behind a wrapper is still "denied on purpose", never "add to allow".
    assert "denied on purpose" in ask._compute_fix("run_command", "nice -n 19 chmod 600 x")


sync = load("sync_mcp", "features/antigravity/sync_mcp.py")
rules_mod = load("install_rules", "features/antigravity/install_rules.py")


@pytest.fixture(autouse=True)
def _temp_delegate_log(tmp_path, monkeypatch):
    # main() logs to state/delegate.jsonl; tests must never write the real one (#229)
    log = tmp_path / "delegate-test.jsonl"
    monkeypatch.setenv("DELEGATE_LOG", str(log))
    denials_log = tmp_path / "agy-denials-test.jsonl"
    monkeypatch.setenv("AGY_DENIALS_LOG", str(denials_log))
    return log


def step(state, cmd="ls", error=None):
    info = {"name": "run_command", "parameters": {"CommandLine": cmd}}
    if error:
        info["error"] = {"type": "TOOL_ERROR", "message": error}
    return {"event": "step_update", "step_update": {"step_type": "tool", "tool_name": "run_command",
                                                     "state": state, "tool_info": info}}


def result(response, status="SUCCESS", denied=None):
    r = {"status": status, "response": response, "num_turns": 1}
    if denied:
        r["denied_actions"] = denied
    return {"event": "result", "result": r}


def fake_agy(tmp_path, events, exit_code=0, stderr=""):
    """Write an executable that prints `events` as JSON lines and records its argv."""
    data = tmp_path / "events.jsonl"
    data.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    argv_log = tmp_path / "argv.json"
    err_data = tmp_path / "stderr.txt"
    err_data.write_text(stderr)
    script = tmp_path / "agy"
    # Absolute interpreter: agy runs with features/antigravity/shims first on PATH, so
    # `env python3` would resolve to the python3 shim and need sandbox-run (not on CI).
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"json.dump(sys.argv[1:], open({str(argv_log)!r}, 'w'))\n"
        f"sys.stderr.write(open({str(err_data)!r}).read())\n"
        f"sys.stdout.write(open({str(data)!r}).read())\n"
        f"sys.exit({exit_code})\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script, argv_log


def run(tmp_path, events, *args, exit_code=0, stderr=""):
    script, argv_log = fake_agy(tmp_path, events, exit_code, stderr=stderr)
    outcome = ask.ask(*args or ("hello",), agy_bin=str(script), cwd=str(tmp_path))
    return outcome, json.loads(argv_log.read_text())


# ── ask_agy: success and the failure modes agy reports as SUCCESS ──────────

def test_clean_success(tmp_path):
    out, argv = run(tmp_path, [step("DONE"), result("the answer\n")])
    assert out["ok"] and out["response"] == "the answer"
    assert "--output-format" in argv and "stream-json" in argv


def test_hard_deny_is_failure_even_when_model_says_done(tmp_path):
    msg = "Permission denied for unsandboxed(ls; touch x). Matches user-configured deny rule."
    out, _ = run(tmp_path, [step("ERROR", "ls; touch x", msg), result("DONE\n")])
    assert not out["ok"]
    assert out["tool_errors"] and "deny rule" in out["tool_errors"][0]["message"]


def read_error(tool, message):
    return {"event": "step_update", "step_update": {
        "step_type": "tool", "tool_name": tool, "state": "ERROR",
        "tool_info": {"name": tool, "parameters": {"Path": "/x"}, "error": {"message": message}}}}


def test_recovered_lookup_error_is_success_with_warning(tmp_path):
    # 2026-10-27: a 603 s flash-high job wrote its full report and was marked failed for
    # a guessed path and a wrong MCP argument it had already worked around
    out, _ = run(tmp_path, [read_error("read_file", "file does not exist"),
                            read_error("call_mcp_tool", "'file_path' is a required property"),
                            result("the report\n")])
    assert out["ok"] and out["response"] == "the report"
    assert len(out["tool_errors"]) == 2 and "warning" in out


def test_denied_read_is_still_failure(tmp_path):
    msg = "permission check failed for read_file \"/home/x/.gemini/log\": Permission denied"
    out, _ = run(tmp_path, [read_error("read_file", msg), result("the report\n")])
    assert not out["ok"]


def test_failed_command_or_edit_is_still_failure(tmp_path):
    for tool in ("run_command", "edit_file"):
        out, _ = run(tmp_path, [read_error(tool, "target content not found"), result("DONE\n")])
        assert not out["ok"], tool


def test_lookup_error_with_empty_response_is_failure(tmp_path):
    out, _ = run(tmp_path, [read_error("read_file", "file does not exist"), result("")])
    assert not out["ok"]


def test_soft_deny_is_failure(tmp_path):
    out, _ = run(tmp_path, [result("", denied=[{"action": "command", "display_name": "RunCommand"}])])
    assert not out["ok"] and out["denied"] == ["RunCommand"]


def test_soft_deny_names_the_command(tmp_path):
    # the denied step ends DONE, not ERROR; denied_actions carries no command (2026-10-26 capture)
    cmd = "touch /tmp/agy-deny-probe.txt"
    out, _ = run(tmp_path, [step("ACTIVE", cmd), step("DONE", cmd),
                            result("", denied=[{"action": "command", "display_name": "RunCommand"}])])
    assert not out["ok"] and out["denied"] == ["RunCommand: touch /tmp/agy-deny-probe.txt"]


def test_soft_deny_without_command_line_shows_parameters(tmp_path):
    ev = {"event": "step_update", "step_update": {
        "step_index": 3, "step_type": "tool", "tool_name": "write_file", "state": "DONE",
        "tool_info": {"name": "write_file", "parameters": {"Path": "/x"}}}}
    out, _ = run(tmp_path, [ev, result("", denied=[{"action": "write"}])])
    assert not out["ok"] and len(out["denied"]) == 1 and '"Path"' in out["denied"][0]


def test_soft_deny_fix_cause_names_allow_rule(tmp_path):
    cmd = "git stash"
    out, _ = run(tmp_path, [step("ACTIVE", cmd), step("DONE", cmd),
                            result("", denied=[{"action": "command", "display_name": "RunCommand"}])])
    assert not out["ok"]
    assert "fix_cause" in out
    fixes = out["fix_cause"]
    assert len(fixes) == 1
    assert fixes[0]["tool"] == "RunCommand"
    assert fixes[0]["input"] == "git stash"
    assert fixes[0]["fix"] == 'add "command(git stash)" to allow in features/antigravity/permissions.json'


def test_soft_deny_fix_cause_denied_command_suggests_alternative(tmp_path):
    cmd = "git grep x"
    out, _ = run(tmp_path, [step("ACTIVE", cmd), step("DONE", cmd),
                            result("", denied=[{"action": "command", "display_name": "RunCommand"}])])
    assert not out["ok"]
    assert "fix_cause" in out
    fixes = out["fix_cause"]
    assert len(fixes) == 1
    assert fixes[0]["tool"] == "RunCommand"
    assert fixes[0]["input"] == "git grep x"
    fix = fixes[0]["fix"]
    assert "to allow in" not in fix
    assert "grep -rn" in fix and "rg" in fix
    assert "denied on purpose" in fix


def test_deny_rule_tool_error_fix_cause(tmp_path):
    msg = "Permission denied for unsandboxed(just test). Matches user-configured deny rule."
    out, _ = run(tmp_path, [step("ERROR", "just test", msg), result("DONE\n")])
    assert not out["ok"]
    assert "fix_cause" in out
    fixes = out["fix_cause"]
    assert len(fixes) == 1
    assert fixes[0]["tool"] == "run_command"
    assert fixes[0]["input"] == "just test"
    assert fixes[0]["fix"] == 'add "command(just test)" to allow in features/antigravity/permissions.json'


def test_path_outside_opt_proj_asks_bill(tmp_path):
    cmd = "touch /tmp/probe.txt"
    out, _ = run(tmp_path, [step("ACTIVE", cmd), step("DONE", cmd),
                            result("", denied=[{"action": "command", "display_name": "RunCommand"}])])
    assert not out["ok"]
    assert "fix_cause" in out
    fixes = out["fix_cause"]
    assert len(fixes) == 1
    assert fixes[0]["input"] == "touch /tmp/probe.txt"
    assert fixes[0]["fix"] == "ask William before allowing: outside /opt/proj or secret-like"

    # Secret-like word
    out_sec = ask.fix_cause({"denied": ["RunCommand: cat .env"]})
    assert len(out_sec) == 1
    assert out_sec[0]["fix"] == "ask William before allowing: outside /opt/proj or secret-like"


def test_ok_with_warning_carries_fix_cause_only_when_deny_matched(tmp_path):
    # Lookup error without deny does not set fix_cause
    out1, _ = run(tmp_path, [read_error("read_file", "file does not exist"),
                             result("the report\n")])
    assert out1["ok"]
    assert "warning" in out1
    assert "fix the cause (see fix_cause) or file it" in out1["warning"]
    assert "fix_cause" not in out1

    # When fix_cause is computed on an ok dictionary, it carries fix_cause only if a deny matched
    out2 = {
        "ok": True,
        "tool_errors": [{"tool": "read_file", "input": '{"Path":"/opt/proj/x"}', "message": "permission check failed"}],
        "denied": []
    }
    causes = ask.fix_cause(out2)
    assert causes == [{"tool": "read_file", "input": '{"Path":"/opt/proj/x"}', "fix": "agy was refused read_file; check features/antigravity/permissions.json"}]


def test_log_denials_writes_and_disabled_by_empty_env(tmp_path, monkeypatch):
    log_file = tmp_path / "custom-denials.jsonl"
    monkeypatch.setenv("AGY_DENIALS_LOG", str(log_file))
    out = {
        "ok": False,
        "fix_cause": [
            {"tool": "RunCommand", "input": "git stash", "fix": 'add "command(git stash)" to allow in features/antigravity/permissions.json'}
        ]
    }
    ask.log_denials(out, "my-proj")
    assert log_file.is_file()
    lines = [json.loads(line) for line in log_file.read_text().splitlines() if line]
    assert len(lines) == 1
    assert lines[0]["project"] == "my-proj"
    assert lines[0]["tool"] == "RunCommand"
    assert lines[0]["input"] == "git stash"
    assert lines[0]["fix"] == 'add "command(git stash)" to allow in features/antigravity/permissions.json'
    assert isinstance(lines[0]["ts"], (int, float))

    # Empty env disables logging
    monkeypatch.setenv("AGY_DENIALS_LOG", "")
    log_file2 = tmp_path / "disabled-denials.jsonl"
    ask.log_denials(out, "my-proj", path=log_file2)
    assert not log_file2.exists()


def test_delegate_run_agy_logs_denials(tmp_path, monkeypatch):
    del_server = load("delegate_server", "scripts/delegate/server.py")
    monkeypatch.setattr(del_server, "PACE_PATH", tmp_path / "agy-pace.json")
    monkeypatch.delenv("AGY_PACE_PER_HOUR", raising=False)
    denials_log = tmp_path / "agy-denials-del.jsonl"
    monkeypatch.setenv("AGY_DENIALS_LOG", str(denials_log))
    fake_ask = lambda *a, **kw: {
        "ok": False,
        "error": "headless mode auto-denied an action not on the allow list",
        "denied": ["RunCommand: git stash"],
        "fix_cause": [{"tool": "RunCommand", "input": "git stash", "fix": 'add "command(git stash)" to allow in features/antigravity/permissions.json'}]
    }
    del_server.run_agy("hello", cwd=str(tmp_path), ask=fake_ask, model="gemini-3.8-flash-medium")
    assert denials_log.is_file()
    lines = [json.loads(line) for line in denials_log.read_text().splitlines() if line]
    assert len(lines) == 1
    assert lines[0]["tool"] == "RunCommand"
    assert lines[0]["input"] == "git stash"
    assert lines[0]["project"] == tmp_path.name


def test_empty_response_is_failure(tmp_path):
    out, _ = run(tmp_path, [result("   \n")])
    assert not out["ok"] and "empty" in out["error"]


def test_non_success_status_is_failure(tmp_path):
    out, _ = run(tmp_path, [result("partial", status="ERROR")])
    assert not out["ok"]


def test_nonzero_exit_and_no_result_is_failure(tmp_path):
    out, _ = run(tmp_path, [{"event": "init"}], exit_code=3)
    assert not out["ok"] and "exit 3" in out["error"]


def _agy_refused_then(tmp_path, second):
    """An agy whose first run ends at a refused command, and whose continued conversation prints `second`."""
    cmd = "/venv/bin/python -m pytest"
    first = [{"event": "init", "conversation_id": "conv-1"}, step("ACTIVE", cmd), step("DONE", cmd),
             result("", denied=[{"action": "command", "display_name": "RunCommand"}])]
    script, runs = tmp_path / "agy", tmp_path / "runs.jsonl"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"open({str(runs)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"events = {second!r} if '--conversation' in sys.argv else {first!r}\n"
        "print('\\n'.join(json.dumps(e) for e in events))\n")
    script.chmod(0o755)
    return str(script), lambda: [json.loads(line) for line in runs.read_text().splitlines()]


@pytest.mark.parametrize("edits", [False, True])
def test_a_refused_command_does_not_cost_the_answer(tmp_path, edits):
    agy, runs = _agy_refused_then(tmp_path, [step("DONE", "ls"), result("the full answer")])
    launches = []
    out = ask.ask("the brief", agy_bin=agy, cwd=str(tmp_path), edits=edits, model="m1",
                  before_launch=lambda: launches.append(1))
    assert out["ok"] and out["response"] == "the full answer"
    assert out["resumed_after_denied"] == ["RunCommand: /venv/bin/python -m pytest"]
    assert out["commands"] == ["/venv/bin/python -m pytest", "ls"]
    assert out["fix_cause"][0]["input"] == "/venv/bin/python -m pytest"   # the refusal is still reported
    assert "refused action" in out["warning"]
    first, second = runs()
    assert second[second.index("--conversation") + 1] == "conv-1"
    assert second[second.index("--model") + 1] == "m1"
    assert "the brief" not in second[second.index("-p") + 1]
    # Same rules as before: nothing but the prompt, the time left and the conversation differs.
    assert {x for x in second if x.startswith("--")} - {x for x in first if x.startswith("--")} == {"--conversation"}
    assert len(launches) == 2                                             # both requests are paced


def test_a_second_refusal_is_not_continued_again(tmp_path):
    again = [{"event": "init", "conversation_id": "conv-1"}, step("DONE", "x"),
             result("", denied=[{"action": "command", "display_name": "RunCommand"}])]
    agy, runs = _agy_refused_then(tmp_path, again)
    out = ask.ask("hi", agy_bin=agy, cwd=str(tmp_path))
    assert not out["ok"] and out["denied"] == ["RunCommand: /venv/bin/python -m pytest"]
    assert "auto-denied" in out["resume_error"] and len(runs()) == 2


@pytest.mark.parametrize("why", ["switched off", "no time left", "paced"])
def test_a_refused_job_is_left_as_it_is(tmp_path, monkeypatch, why):
    agy, runs = _agy_refused_then(tmp_path, [result("the full answer")])
    kwargs, launches = {}, []
    if why == "switched off":
        monkeypatch.setenv("AGY_RESUME", "off")
    elif why == "no time left":
        kwargs["timeout"] = 59
    else:
        def pace():
            launches.append(1)
            return {"ok": False, "error": "agy_paced"} if len(launches) > 1 else None
        kwargs["before_launch"] = pace
    out = ask.ask("hi", agy_bin=agy, cwd=str(tmp_path), **kwargs)
    assert not out["ok"] and out["denied"] and len(runs()) == 1
    assert out["error"] != "agy_paced"      # the server would read that as "never started"


def test_conversation_id_captured_from_init(tmp_path):
    out, _ = run(tmp_path, [{"event": "init", "conversation_id": "conv-4d9b427c"}, result("ok")])
    assert out["ok"] and out["conversation_id"] == "conv-4d9b427c"


def test_conversation_id_captured_from_nested_init(tmp_path):
    out, _ = run(tmp_path, [{"event": "init", "init": {"conversation_id": "conv-nested-987"}}, result("ok")])
    assert out["ok"] and out["conversation_id"] == "conv-nested-987"


def test_edits_flag_and_timeout_passed(tmp_path):
    script, argv_log = fake_agy(tmp_path, [result("ok")])
    ask.ask("p", agy_bin=str(script), cwd=str(tmp_path), edits=True, timeout=42)
    argv = json.loads(argv_log.read_text())
    assert argv[argv.index("--mode") + 1] == "accept-edits"
    assert argv[argv.index("--print-timeout") + 1] == "42s"


def test_cli_exit_codes(tmp_path, capsys):
    script, _ = fake_agy(tmp_path, [result("fine")])
    assert ask.main(["--agy-bin", str(script), "--cwd", str(tmp_path), "q"]) == 0
    assert capsys.readouterr().out.strip() == "fine"
    script, _ = fake_agy(tmp_path, [result("", denied=[{"display_name": "RunCommand"}])])
    assert ask.main(["--agy-bin", str(script), "--cwd", str(tmp_path), "q"]) == 1
    assert json.loads(capsys.readouterr().err)["ok"] is False


def test_status_error_with_final_error_detail(tmp_path):
    r = {"status": "ERROR", "response": "", "error": "Individual quota reached. Resets in 2h0m0s"}
    out, _ = run(tmp_path, [{"event": "result", "result": r}])
    assert not out["ok"]
    assert out["error"] == "status ERROR"
    assert out["detail"] == "Individual quota reached. Resets in 2h0m0s"


def test_status_error_with_stderr_detail(tmp_path):
    r = {"status": "ERROR", "response": ""}
    stderr = "agent executor error: RESOURCE_EXHAUSTED: Resets in 5h"
    out, _ = run(tmp_path, [{"event": "result", "result": r}], stderr=stderr)
    assert not out["ok"]
    assert out["error"] == "status ERROR"
    assert out["detail"] == stderr


def test_status_error_with_tool_error_detail(tmp_path):
    msg = "edit_file: target content not found"
    tool_ev = step("ERROR", cmd="edit_file", error=msg)
    r = {"status": "ERROR", "response": ""}
    out, _ = run(tmp_path, [tool_ev, {"event": "result", "result": r}])
    assert not out["ok"]
    assert out["error"] == "status ERROR"
    assert out["detail"] == msg


def test_non_ok_branches_capture_stderr_detail(tmp_path):
    stderr = "warning: disk nearly full"
    out, _ = run(tmp_path, [result("   \n")], stderr=stderr)
    assert not out["ok"]
    assert out["detail"] == stderr


def test_tool_tally_and_mcp_attribution(tmp_path):
    events = [
        {"event": "step_update", "step_update": {"step_index": 1, "step_type": "tool", "tool_name": "run_command", "state": "ACTIVE"}},
        {"event": "step_update", "step_update": {"step_index": 1, "step_type": "tool", "tool_name": "run_command", "state": "DONE"}},
        {"event": "step_update", "step_update": {"step_index": 2, "step_type": "tool", "tool_name": "run_command", "state": "DONE"}},
        {"event": "step_update", "step_update": {"step_index": 3, "step_type": "tool", "tool_name": "call_mcp_tool", "state": "DONE",
                                                 "tool_info": {"parameters": {"ServerName": "jcodemunch", "ToolName": "search_symbols"}}}},
        {"event": "step_update", "step_update": {"step_index": 4, "step_type": "tool", "tool_name": "call_mcp_tool", "state": "DONE",
                                                 "tool_info": {"parameters": {}}}},
        result("done")
    ]
    out, _ = run(tmp_path, events)
    assert out["ok"]
    assert out["tools"] == {"run_command": 2, "mcp:jcodemunch": 1, "mcp": 1}


# Refinery-96 11-30: a read-only review job wrote notes to its scratch folder and was auto-denied,
# and fix_cause blamed it on "outside /opt/proj".
def test_scratch_rules_cover_only_the_scratch_root(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = os.path.realpath(tmp_path / ".cache" / "agy-scratch")
    assert perms.scratch_rules() == [f"read_file({root}/)", f"write_file({root}/)"]
    assert all(perms._sandbox_loadable(r) for r in perms.scratch_rules())


def test_fix_cause_does_not_call_the_scratch_folder_outside(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    note = tmp_path / ".cache" / "agy-scratch" / "repo-1234abcd" / "notes.txt"
    assert not ask._is_outside_opt_proj(f"write {note}")
    assert ask._is_outside_opt_proj(f"write {tmp_path / '.cache' / 'other' / 'x'}")


# ── apply_permissions: merge without clobbering agy's own keys ──────────────

def test_merge_keeps_other_keys_and_is_idempotent(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"trustedWorkspaces": ["/a"]}))
    rules = {"allow": ["command(ls)"], "deny": ["command(rm)"], "ask": []}
    assert perms.apply(settings, rules) is True
    data = json.loads(settings.read_text())
    assert data["trustedWorkspaces"] == ["/a"]
    assert data["permissions"]["allow"] == ["command(ls)"]
    assert oct(settings.stat().st_mode & 0o777) == "0o600"
    assert perms.apply(settings, rules) is False          # unchanged: no rewrite
    assert (tmp_path / "settings.json.bak").exists()


def _shipped_rules():
    return json.loads((REPO / "features/antigravity/permissions.json").read_text())


def test_agy_settings_carry_no_glob_read_file_rules():
    # 11-29/11-30: agy's command sandbox refuses "deny **/.env: globs not supported" and the job dies
    # ... and "deny .git/: non-absolute file path" (11-30 live test): file rules must be absolute
    out = perms.for_agy(_shipped_rules())
    files = [r for r in out["deny"] if not r.startswith(("command(", "mcp("))]
    assert files and all(r[r.index("(") + 1:].startswith("/") and "*" not in r for r in files), files
    assert "command(rm)" in out["deny"] and "mcp(memweave/*)" in out["deny"]   # other denies stay
    assert "read_file(/opt/proj/business)" in out["deny"]


def test_permissions_json_keeps_secret_globs_for_the_packet_guard():
    # delegate/server.py _secret_globs() reads these; removing them would let packets carry secrets
    deny = _shipped_rules()["deny"]
    assert {"read_file(**/.env)", "read_file(**/*secret*)", "read_file(**/id_rsa*)"} <= set(deny)


def test_every_stripped_glob_is_masked_by_the_jail():
    # the jail is the wall once the globs are gone: each glob's name pattern must be in its find
    jail = (REPO / "features/antigravity/agy-jail").read_text()
    names = set(re.findall(r"-i?name '?([^' )\\]+)'?", jail))
    for r in _shipped_rules()["deny"]:
        if r.startswith("read_file(") and "*" in r:
            pat = r[len("read_file("):-1].removeprefix("**/")
            assert pat in names, f"{r} is stripped from agy's settings but the jail doesn't mask {pat}"


def test_local_only_paths_keep_an_exact_deny_in_agys_settings():
    deny = perms.for_agy(_shipped_rules())["deny"]
    rules = [r[len("read_file("):-1].rstrip("/") for r in deny if r.startswith("read_file(")]
    for raw in (REPO / "config/delegate-local-only.txt").read_text().splitlines():
        path = raw.split("#", 1)[0].strip().rstrip("/")
        if path:
            assert any(path == r or path.startswith(r + "/") for r in rules), f"{path} lost its deny"


def test_merge_creates_missing_file(tmp_path):
    settings = tmp_path / "sub" / "settings.json"
    perms.apply(settings, {"allow": [], "deny": ["command(rm)"], "ask": []})
    assert json.loads(settings.read_text())["permissions"]["deny"] == ["command(rm)"]


def test_shipped_rules_have_no_wildcards_and_deny_destructive():
    rules = json.loads((REPO / "features/antigravity/permissions.json").read_text())
    # read_url(*) is the one catch-all: web research is what agy is for (William, 2026-10-25)
    joined = " ".join(r for r in rules["allow"] if r != "read_url(*)")
    assert "(*)" not in joined and "regex:" not in joined
    for must in ("command(rm)", "command(sudo)", "command(git push)", "command(curl)",
                 "mcp(jdocmunch/delete_index)", "mcp(jdatamunch/delete_dataset)"):
        assert must in rules["deny"]
    assert not set(rules["allow"]) & set(rules["deny"])
    # write-capable servers are never wholesale-allowed
    assert "mcp(serena/*)" not in rules["allow"] and "mcp(duckdb/*)" not in rules["allow"]


def test_extra_reads_follow_the_jail_list(tmp_path):
    # rhcsa-lab's simulator cache was mounted by the jail but had no read allow (2026-11-29)
    mounted, private, nested = tmp_path / "sim", tmp_path / "priv", tmp_path / "priv" / "inner"
    nested.mkdir(parents=True)
    mounted.mkdir()
    one_file = tmp_path / "tasks.yml"
    one_file.write_text("x")
    extra = tmp_path / "extra.txt"
    extra.write_text(f"# comment\n{mounted}   # trailing comment\n\n{nested}\n{tmp_path}/missing\n{one_file}\n")
    local = tmp_path / "local.txt"
    local.write_text(f"{private}\n")
    reads = perms.extra_reads(extra, local, env={})
    assert reads == [f"read_file({mounted}/)", f"read_file({one_file})"]   # local-only and missing skipped
    env_dir = tmp_path / "env"
    env_dir.mkdir()
    assert f"read_file({env_dir}/)" in perms.extra_reads(extra, local, env={"AGY_JAIL_EXTRA": str(env_dir)})
    assert perms.extra_reads(extra, local, env={"DELEGATE_LOCAL_ONLY": str(mounted)}) == [f"read_file({one_file})"]
    # no local-only list: fail closed, like the jail
    assert perms.extra_reads(extra, tmp_path / "nope.txt", env={}) == []
    # listed in the file and in AGY_JAIL_EXTRA: one rule (Codex review, 11-29)
    assert perms.extra_reads(extra, local, env={"AGY_JAIL_EXTRA": str(mounted)}).count(f"read_file({mounted}/)") == 1
    # unreadable local-only list: fail closed, don't crash
    local.chmod(0)
    try:
        assert perms.extra_reads(extra, local, env={}) == [] or os.geteuid() == 0
    finally:
        local.chmod(0o644)


def test_extra_reads_expand_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".cache" / "x").mkdir(parents=True)
    extra, local = tmp_path / "extra.txt", tmp_path / "local.txt"
    extra.write_text("~/.cache/x\n")
    local.write_text("/nowhere\n")
    assert perms.extra_reads(extra, local, env={}) == [f"read_file({tmp_path}/.cache/x/)"]


def test_with_extras_appends_without_duplicates():
    rules = {"allow": ["command(ls)", "read_file(/a/)"], "deny": ["command(rm)"], "ask": []}
    out = perms.with_extras(rules, ["read_file(/a/)", "read_file(/b/)"])
    assert out["allow"] == ["command(ls)", "read_file(/a/)", "read_file(/b/)"]
    assert out["deny"] == ["command(rm)"] and rules["allow"] == ["command(ls)", "read_file(/a/)"]


def test_read_only_lookups_are_allowed():
    # a Gemini job died on `which sandbox-run`, its first look at PATH (2026-10-26)
    # Sonnet and Flash probe the shell with `true` and agy cancels the run on it (2026-11-29, 7 jobs)
    rules = json.loads((REPO / "features/antigravity/permissions.json").read_text())
    for cmd in ("which", "basename", "dirname", "realpath", "readlink", "date", "sleep", "ps", "local-health",
                "true"):
        assert f"command({cmd})" in rules["allow"]
    assert "command(git grep)" not in rules["allow"]
    assert "command(git grep -O)" in rules["deny"]
    assert "command(git grep --open-files-in-pager)" in rules["deny"]
    assert "command(grep)" in rules["allow"] and "command(rg)" in rules["allow"]
    # no echo: a redirect (`echo x > f`) would write, and the matcher isn't known to refuse it
    assert "command(echo)" not in rules["allow"]


def test_git_add_is_allowed_but_never_forced():
    # headless agy couldn't stage its work; -f would stage ignored files such as private data
    rules = json.loads((REPO / "features/antigravity/permissions.json").read_text())
    assert "command(git add)" in rules["allow"]
    assert "command(git add -f)" in rules["deny"]
    assert "command(git add --force)" in rules["deny"]
    assert "command(git commit)" not in rules["allow"]
    assert "command(git push)" in rules["deny"]


# ── sync_mcp: Claude user-scope servers -> agy mcp_config.json ───────────────

def test_sync_mcp_copies_servers_keeps_others_and_is_private(tmp_path):
    claude = tmp_path / ".claude.json"
    claude.write_text(json.dumps({"mcpServers": {
        "jcodemunch": {"type": "stdio", "command": "/v/jcodemunch-mcp", "args": [], "env": {}},
        "context7": {"command": "npx", "args": ["-y", "c7"], "env": {"CONTEXT7_API_KEY": "k"}},
        "remote": {"type": "http", "url": "https://x/mcp", "headers": {"A": "b"}},
    }, "other": 1}))
    target = tmp_path / "config" / "mcp_config.json"
    target.parent.mkdir()
    target.write_text("")                                      # agy ships it empty
    assert sync.sync(claude, target) == ["context7", "jcodemunch", "remote"]
    data = json.loads(target.read_text())["mcpServers"]
    assert data["jcodemunch"] == {"command": "/v/jcodemunch-mcp", "args": []}
    assert data["context7"]["env"] == {"CONTEXT7_API_KEY": "k"}
    assert data["remote"] == {"url": "https://x/mcp", "headers": {"A": "b"}}
    assert oct(target.stat().st_mode & 0o777) == "0o600"
    # a server added on the agy side survives a re-sync
    d = json.loads(target.read_text()); d["mcpServers"]["mine"] = {"command": "x"}
    target.write_text(json.dumps(d))
    sync.sync(claude, target)
    assert "mine" in json.loads(target.read_text())["mcpServers"]


# ── install_rules: marker-delimited block in a user-owned rules file ─────────

def test_rules_block_appends_then_replaces_only_its_block(tmp_path):
    target = tmp_path / "GEMINI.md"
    target.write_text("# Global Personal Memory\n\n- keep me\n")
    rules_mod.install(target, "<!-- S -->\nv1\n<!-- E -->", "<!-- S -->", "<!-- E -->")
    rules_mod.install(target, "<!-- S -->\nv2\n<!-- E -->", "<!-- S -->", "<!-- E -->")
    text = target.read_text()
    assert text.startswith("# Global Personal Memory\n\n- keep me\n")
    assert "v2" in text and "v1" not in text and text.count("<!-- S -->") == 1
    assert (tmp_path / "GEMINI.md.bak").exists()


def test_shipped_rules_block_includes_claude_md_and_fits():
    # agy counts characters of GEMINI.md plus the included policy; 11-29 it logged "Global rule
    # truncated from 24389 characters to 24002" while the old byte check passed. 500 is room for
    # the user's own text above the block (~490 on the desktop), 100 for agy's include overhead.
    block = rules_mod.render_block((REPO / "features/antigravity/rules-block.md").read_text())
    assert f"@[Routing policy]({rules_mod.POLICY})" in block
    policy = rules_mod.render_policy((REPO / "CLAUDE.md").read_text())
    assert "<!--" not in policy and "Install / verify" not in policy and "## Operating rules" in policy
    assert len(block) + len(policy) + 500 + 100 <= rules_mod.CAP


def test_policy_copy_follows_content_not_mtime(tmp_path):
    src, dst = tmp_path / "CLAUDE.md", tmp_path / "g" / "uncle-j-policy.md"
    src.write_text("# P\n<!-- note -->\nrule\n\n*Install / verify: x.\n**Edit the repo copy; y are reverted.***\n")
    assert rules_mod.sync_policy(src, dst) is True
    assert dst.read_text() == "# P\n\nrule\n"
    assert rules_mod.sync_policy(src, dst) is False                # same content: no rewrite
    src.write_text("# P\nolder worktree\n")
    os.utime(src, (1, 1))                                          # older than the copy, still differs
    assert rules_mod.sync_policy(src, dst) is True and "older worktree" in dst.read_text()
    assert rules_mod.sync_policy(tmp_path / "missing.md", tmp_path / "x.md") is False   # no crash


def test_render_policy_drops_claude_only_regions():
    sample = (
        "# Header\n\n"
        "keep before\n\n"
        "<!-- claude-only -->\n"
        "secret claude section\n"
        "line two\n"
        "<!-- /claude-only -->\n\n"
        "keep after\n"
    )
    rendered = rules_mod.render_policy(sample)
    assert "secret claude section" not in rendered
    assert "claude-only" not in rendered
    assert rendered == "# Header\n\nkeep before\n\nkeep after\n"


def test_install_rules_keeps_the_policy_next_to_its_target(tmp_path):
    target = tmp_path / "GEMINI.md"
    rules_mod.main(["--target", str(target)])
    assert (tmp_path / "uncle-j-policy.md").is_file()
    assert f"@[Routing policy]({tmp_path / 'uncle-j-policy.md'})" in target.read_text()
    rules_mod.main(["--target", str(target), "--uninstall"])
    assert not (tmp_path / "uncle-j-policy.md").exists()


def test_code_quoting_the_sandbox_error_does_not_fail_the_job(tmp_path):
    # agy review, 11-29: `cat scripts/ask_agy.py` prints the pattern; only agy's own line counts
    code = 'x = 1\n_SANDBOX_ERROR = "Command failed to run: sandbox configuration error: ..."\n'
    events = [{"event": "step_update", "step_update": {"step_index": 1, "step_type": "tool",
               "tool_name": "run_command", "state": "DONE",
               "tool_info": {"parameters": {"CommandLine": "cat scripts/ask_agy.py"},
                             "output": "Created At: x\nCompleted At: y\n" + code}}},
              result("read it")]
    out, _ = run(tmp_path, events)
    assert out["ok"] is True


def test_sandbox_configuration_error_fails_the_job(tmp_path):
    # 11-29: agy's own sandbox refused our ** deny globs; the step was DONE and the job "ok"
    msg = "Command failed to run: sandbox configuration error: deny **/.env: globs not supported."
    output = f"Created At: 2026-11-29T17:33:55-05:00\nCompleted At: 2026-11-29T17:33:55-05:00\n{msg}\n\nNo output from the command."
    events = [{"event": "step_update", "step_update": {"step_index": 1, "step_type": "tool",
               "tool_name": "run_command", "state": "DONE",
               "tool_info": {"parameters": {"CommandLine": "ls -d /"}, "output": output}}},
              result(msg)]
    out, _ = run(tmp_path, events)
    assert out["ok"] is False
    assert any("sandbox configuration error" in e["message"] for e in out["tool_errors"])


def test_sandbox_message_in_a_read_file_does_not_fail_the_job(tmp_path):
    events = [read_step(1, "DONE", "/opt/proj/x/ask_agy.py"),
              result("The wrapper matches 'sandbox configuration error: ...' in run_command steps.")]
    out, _ = run(tmp_path, events)
    assert out["ok"] is True


def test_rules_tell_agy_to_bypass_its_own_sandbox():
    text = (REPO / "features/antigravity/rules-block.md").read_text()
    assert "Set `BypassSandbox: true` on every run_command" in text


def test_sync_mcp_never_gives_agy_delegate_or_memweave(tmp_path):
    # delegate's ask_agy inside agy would let agy call itself; memweave holds local-only transcripts
    claude = tmp_path / "claude_user.json"
    claude.write_text(json.dumps({"mcpServers": {
        "delegate": {"command": "/v/python", "args": ["delegate/server.py"]},
        "memweave": {"command": "/v/python", "args": ["mw_mcp.py"]},
        "context7": {"command": "/v/python", "args": ["c7.py"]},
    }}))
    target = tmp_path / "mcp_config.json"
    target.write_text(json.dumps({"mcpServers": {"delegate": {"command": "old"}, "memweave": {"command": "old"}}}))
    assert sync.sync(claude, target) == ["context7"]
    assert set(json.loads(target.read_text())["mcpServers"]) == {"context7"} | set(sync.AGY_EXTRA)


def test_agy_may_not_call_memweave():
    rules = json.loads((REPO / "features/antigravity/permissions.json").read_text())
    assert "mcp(memweave/*)" in rules["deny"] and "mcp(memweave/*)" not in rules["allow"]


def test_sync_mcp_always_gives_agy_a_pinned_fetch_server(tmp_path):
    # headless agy has no web tool of its own (read_url isn't registered in print mode)
    claude = tmp_path / "claude_user.json"
    claude.write_text(json.dumps({"mcpServers": {}}))
    target = tmp_path / "mcp_config.json"
    sync.sync(claude, target)
    fetch = json.loads(target.read_text())["mcpServers"]["fetch"]
    assert fetch["command"] == "uvx" and fetch["args"][0].startswith("mcp-server-fetch==")
    assert "--allow-private-ips" not in fetch["args"]
    # a robots.txt 403 (texaslottery.com, 2026-11-21) made agy refuse official public data
    assert "--ignore-robots-txt" in fetch["args"]
    rules = json.loads((REPO / "features/antigravity/permissions.json").read_text())
    assert "mcp(fetch/*)" in rules["allow"]


# ── shims: sandboxed habitual commands ──────────────────────────────────────

@pytest.fixture
def offline_bwrap():
    if reason := bwrap_unusable_reason():
        pytest.skip(reason)
    probe = subprocess.run(["bwrap", "--unshare-net", "--ro-bind", "/", "/", "/bin/true"],
                           capture_output=True, text=True, timeout=20)
    if probe.returncode:
        pytest.skip(f"bubblewrap cannot start an offline sandbox: {probe.stderr.strip()}")


def test_agy_jail_resolves_sandbox_run_from_its_own_checkout(tmp_path):
    if reason := bwrap_unusable_reason():
        pytest.skip(reason)
    home = tmp_path / "home"
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "sandbox-run").symlink_to(tmp_path / "other-checkout" / "sandbox-run")
    job = tmp_path / "job"
    (job / ".venv" / "bin").mkdir(parents=True)
    env = {"HOME": str(home), "PATH": f"{ask.SHIMS}:{bin_dir}:/usr/bin:/bin"}
    out = subprocess.run(
        [str(ask.JAIL), str(job), "/bin/sh", "-ec",
         'test -d .venv/bin; test -x "$(command -v sandbox-run)"; command -v sandbox-run'],
        env=env, capture_output=True, text=True, timeout=20,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == str(ask.SHIMS / "sandbox-run")


def test_shimmed_pytest_resolves_to_local_venv(tmp_path, offline_bwrap):
    venv_bin = tmp_path / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    fake_pytest = venv_bin / "pytest"
    fake_pytest.write_text("#!/bin/sh\necho 'local-venv-pytest'\n")
    fake_pytest.chmod(fake_pytest.stat().st_mode | stat.S_IXUSR | stat.S_IRUSR)

    sandbox_dir = REPO / "features" / "antigravity"
    shims_dir = sandbox_dir / "shims"

    # Simulate running outside sandbox (where /run/sandbox-run-inside does not exist).
    # If the test runner is itself in a sandbox, mask /run with a tmpfs so the shim
    # executes its outside-sandbox branch (exec sandbox-run pytest).
    run_marker = Path("/run/sandbox-run-inside")
    if run_marker.exists():
        cmd = [
            "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", "/run", "--bind", str(tmp_path), str(tmp_path),
            "--chdir", str(tmp_path),
            "--setenv", "PATH", f"{shims_dir}:{sandbox_dir}:{os.environ['PATH']}",
            "pytest",
        ]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    else:
        env = {**os.environ, "PATH": f"{shims_dir}:{sandbox_dir}:{os.environ['PATH']}"}
        out = subprocess.run(["pytest"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)

    assert out.returncode == 0
    assert out.stdout.strip() == "local-venv-pytest"


def test_shimmed_command_never_reenters_shim(tmp_path, offline_bwrap):
    sandbox_script = REPO / "features" / "antigravity" / "sandbox-run"
    shims_dir = REPO / "features" / "antigravity" / "shims"

    # Inside sandbox-run with shims first on PATH:
    # 1. Python executes system python directly, not re-invoking the shim
    check_code = (
        "import os, sys; "
        f"shim = {str(shims_dir / 'python3')!r}; "
        "assert os.path.realpath(sys.executable) != os.path.realpath(shim); "
        "print('direct-exec')"
    )
    cmd = f"PATH={shims_dir}:$PATH python3 -c {check_code!r}"
    out = subprocess.run(["bash", str(sandbox_script), "sh", "-c", cmd],
                         cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0
    assert out.stdout.strip() == "direct-exec"

    # 2. Inside sandbox, a shimmed tool finds the next binary on PATH and does not recurse
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_tool = bin_dir / "pytest"
    fake_tool.write_text("#!/bin/sh\necho 'real-binary'\n")
    fake_tool.chmod(fake_tool.stat().st_mode | stat.S_IXUSR | stat.S_IRUSR)

    cmd2 = f"PATH={shims_dir}:{bin_dir}:$PATH pytest"
    out2 = subprocess.run(["bash", str(sandbox_script), "sh", "-c", cmd2],
                          cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert out2.returncode == 0
    assert out2.stdout.strip() == "real-binary"


# ── agy's own --print-timeout: name it, never file it under tool errors ───────
# 2026-10-26: two 20-minute timeouts were logged as "a tool call failed", so
# `just offload` counted them as tool failures and nobody looked at them.

TIMEOUT_STDERR = "poll.go:188: Print mode: print timeout after 20m0s\n"


def test_print_timeout_with_lookup_error_is_named(tmp_path):
    out, _ = run(tmp_path, [read_error("read_file", "file does not exist"), result("")],
                 stderr=TIMEOUT_STDERR)
    assert not out["ok"] and "print timeout" in out["error"]


def test_print_timeout_with_partial_response_is_failure(tmp_path):
    out, _ = run(tmp_path, [step("DONE"), result("half a report\n")], stderr=TIMEOUT_STDERR)
    assert not out["ok"] and "print timeout" in out["error"]
    assert out["partial_response"] == "half a report"


def test_print_timeout_preserves_streamed_partial_response(tmp_path):
    events = [{"event": "step_update", "step_update": {"step_type": "text", "text_delta": text}}
              for text in ("half ", "a report\n")]
    out, _ = run(tmp_path, events, exit_code=1, stderr=TIMEOUT_STDERR)
    assert out["ok"] is False
    assert out["partial_response"] == "half a report"
    assert "Split the job into smaller prompts" in out["error"]


def test_process_timeout_preserves_streamed_partial_response(tmp_path, monkeypatch):
    script, _ = fake_agy(tmp_path, [])
    event = {"event": "step_update", "step_update": {
        "step_type": "text", "text_delta": "half a report\n"}}

    def timeout(cmd, **kwargs):
        output = json.dumps(event).encode() + b'\n{"event":'
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"], output=output)

    monkeypatch.setattr(ask.subprocess, "run", timeout)
    out = ask.ask("p", agy_bin=str(script), cwd=str(tmp_path), timeout=600)
    assert out["ok"] is False
    assert out["error"] == "agy did not finish within 660s"
    assert out["partial_response"] == "half a report"


def test_print_timeout_omits_partial_response_when_no_text_was_captured(tmp_path):
    out, _ = run(tmp_path, [step("DONE"), result(" \n")], stderr=TIMEOUT_STDERR)
    assert out["ok"] is False
    assert "partial_response" not in out


def test_print_timeout_without_result_event_is_named(tmp_path):
    out, _ = run(tmp_path, [step("DONE")], exit_code=1, stderr=TIMEOUT_STDERR)
    assert not out["ok"] and "print timeout" in out["error"]
    assert "partial_response" not in out


# ── CLI runs land in delegate.jsonl so `just offload` counts them ─────────────
# 2026-10-29: every agy job of 10-28/10-29 ran from Bash and the report never saw it.

def read_log(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_cli_success_is_logged(tmp_path, _temp_delegate_log):
    script, _ = fake_agy(tmp_path, [result("fine")])
    ask.main(["--agy-bin", str(script), "--cwd", str(tmp_path), "--model", "m1", "q"])
    (rec,) = read_log(_temp_delegate_log)
    assert rec["task"] is None   # the CLI has no --task
    assert rec["backend"] == "agy" and rec["model"] == "m1" and rec["ok"] is True
    assert rec["via"] == "cli" and rec["project"] == tmp_path.name
    assert isinstance(rec["seconds"], float) and "error" not in rec


def test_cli_failure_is_logged_with_error(tmp_path, _temp_delegate_log):
    script, _ = fake_agy(tmp_path, [result("")])
    ask.main(["--agy-bin", str(script), "--cwd", str(tmp_path), "q"])
    (rec,) = read_log(_temp_delegate_log)
    assert rec["ok"] is False and rec["error"] == "empty response"
    assert rec["model"] == "agy-default"


def test_cli_log_disabled_by_empty_env(tmp_path, monkeypatch, _temp_delegate_log):
    monkeypatch.setenv("DELEGATE_LOG", "")
    script, _ = fake_agy(tmp_path, [result("fine")])
    assert ask.main(["--agy-bin", str(script), "--cwd", str(tmp_path), "q"]) == 0
    assert not _temp_delegate_log.exists()


def test_library_ask_does_not_log(tmp_path, _temp_delegate_log):
    # the delegate server calls ask() and logs itself; logging there too would double-count
    run(tmp_path, [result("fine")])
    assert not _temp_delegate_log.exists()


# --- agy friction review 11-06, item E: recovered write errors ---

def write_step(idx, state, path, error=None):
    info = {"name": "write_file", "parameters": {"TargetFile": path, "CodeContent": "x"}}
    if error:
        info["error"] = {"message": error}
    return {"event": "step_update", "step_update": {"step_index": idx, "step_type": "tool",
                                                    "tool_name": "write_file", "state": state, "tool_info": info}}


def test_write_error_then_retry_on_same_file_is_recovered(tmp_path):
    # 11-06: relative-path write_file calls failed, the absolute retries worked, and the
    # result said ok: false with every file written.
    events = [write_step(1, "ERROR", "draft.md", "path must be absolute"),
              write_step(2, "DONE", str(tmp_path / "draft.md")), result("wrote draft.md")]
    out, _ = run(tmp_path, events)
    assert out["ok"] and out["tool_errors"] == []
    assert len(out["recovered_errors"]) == 1 and "retry" in out["warning"]


def test_write_error_on_a_different_file_still_fails(tmp_path):
    events = [write_step(1, "ERROR", "a/draft.md", "path must be absolute"),
              write_step(2, "DONE", str(tmp_path / "b" / "draft.md")), result("wrote it")]
    out, _ = run(tmp_path, events)
    assert not out["ok"] and len(out["tool_errors"]) == 1 and "recovered_errors" not in out


def test_shared_content_is_not_a_shared_file(tmp_path):
    def w(idx, state, path, error=None):
        ev = write_step(idx, state, path, error)
        ev["step_update"]["tool_info"]["parameters"]["CodeContent"] = "see docs/setup.md"
        return ev
    events = [w(1, "ERROR", "a.md", "path must be absolute"), w(2, "DONE", str(tmp_path / "b.md")), result("ok")]
    out, _ = run(tmp_path, events)
    assert not out["ok"] and "recovered_errors" not in out


def test_denied_write_is_never_recovered(tmp_path):
    events = [write_step(1, "ERROR", str(tmp_path / "x.md"), "permission denied by deny rule"),
              write_step(2, "DONE", str(tmp_path / "x.md")), result("done")]
    out, _ = run(tmp_path, events)
    assert not out["ok"] and "recovered_errors" not in out


def test_commands_agy_ran_are_listed(tmp_path):
    events = [{"event": "step_update", "step_update": {"step_index": 1, "step_type": "tool", "tool_name": "run_command",
               "state": "DONE", "tool_info": {"parameters": {"CommandLine": "ls -la"}}}}, result("done")]
    out, _ = run(tmp_path, events)
    assert out["commands"] == ["ls -la"]


def test_edits_brief_names_the_absolute_folder(tmp_path):
    script, argv_log = fake_agy(tmp_path, [result("ok")])
    ask.ask("write notes.md", agy_bin=str(script), cwd=str(tmp_path), edits=True)
    argv = json.loads(argv_log.read_text())
    prompt = argv[argv.index("-p") + 1]
    assert prompt.startswith(f"Your working folder is {tmp_path}.") and prompt.endswith("write notes.md")


# 11-22: with `git checkout -- HANDOFF.md` denied, agy rewrote the file with python and erased
# the caller's uncommitted edit. ask() now backs up uncommitted files and reports any it changed.

@pytest.fixture
def dirty_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    git("init", "-q")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (repo / "HANDOFF.md").write_text("committed\n")
    (repo / "other.md").write_text("committed\n")
    git("add", ".")
    git("commit", "-qm", "init")
    (repo / "HANDOFF.md").write_text("committed\ncaller's uncommitted edit\n")
    (repo / "new.txt").write_text("untracked work\n")
    monkeypatch.setattr(ask, "BACKUPS", tmp_path / "backups")
    return repo


def test_an_edits_job_that_rewrites_uncommitted_work_is_reported_with_a_backup(dirty_repo, monkeypatch):
    def job(prompt, agy_bin, cwd, edits, timeout, model):
        (Path(cwd) / "HANDOFF.md").write_bytes(b"committed\n")  # what agy did on 11-22
        return {"ok": True, "response": "done"}
    monkeypatch.setattr(ask, "_ask", job)
    out = ask.ask("p", cwd=str(dirty_repo), edits=True)
    assert [Path(h["path"]).name for h in out["overwrote_uncommitted"]] == ["HANDOFF.md"]
    assert "caller's uncommitted edit" in Path(out["overwrote_uncommitted"][0]["backup"]).read_text()
    assert "uncommitted" in out["warning"]


def test_an_edits_job_that_leaves_uncommitted_work_alone_leaves_no_backup(dirty_repo, monkeypatch, tmp_path):
    def job(prompt, agy_bin, cwd, edits, timeout, model):
        (Path(cwd) / "other.md").write_text("agy's own edit\n")  # a clean file: not the caller's work
        return {"ok": True, "response": "done"}
    monkeypatch.setattr(ask, "_ask", job)
    out = ask.ask("p", cwd=str(dirty_repo), edits=True)
    assert "overwrote_uncommitted" not in out and "warning" not in out
    assert not any((tmp_path / "backups").rglob("*.md"))


def test_a_staged_rename_backs_up_the_new_name_and_not_the_old_path(dirty_repo, tmp_path):
    subprocess.run(["git", "-C", str(dirty_repo), "mv", "other.md", "renamed file.md"], check=True)
    saved = ask.snapshot_uncommitted(str(dirty_repo), tmp_path / "snap")
    names = sorted(p.name for p, _ in saved)
    assert names == ["HANDOFF.md", "new.txt", "renamed file.md"], names


def test_a_job_that_restores_a_file_the_caller_deleted_is_reported(dirty_repo, monkeypatch):
    (dirty_repo / "other.md").unlink()
    def job(prompt, agy_bin, cwd, edits, timeout, model):
        (Path(cwd) / "other.md").write_text("committed\n")
        return {"ok": True, "response": "done"}
    monkeypatch.setattr(ask, "_ask", job)
    out = ask.ask("p", cwd=str(dirty_repo), edits=True)
    assert [Path(h["path"]).name for h in out["overwrote_uncommitted"]] == ["other.md"]


def test_one_unreadable_file_does_not_drop_the_rest(dirty_repo, tmp_path, monkeypatch):
    real = shutil.copy2
    def copy2(src, dst, **kw):
        if Path(src).name == "new.txt":
            raise PermissionError("denied")
        return real(src, dst, **kw)
    monkeypatch.setattr(ask.shutil, "copy2", copy2)
    errors = []
    saved = ask.snapshot_uncommitted(str(dirty_repo), tmp_path / "snap", errors)
    assert [p.name for p, _ in saved] == ["HANDOFF.md"] and "new.txt" in errors[0]


def test_tracked_work_is_backed_up_before_the_untracked_cap(dirty_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(ask, "SNAPSHOT_MAX_FILES", 2)
    (dirty_repo / "aaa").mkdir()
    for k in range(5):
        (dirty_repo / "aaa" / f"{k}.txt").write_text("x")
    errors = []
    names = [p.name for p, _ in ask.snapshot_uncommitted(str(dirty_repo), tmp_path / "snap", errors)]
    assert names[0] == "HANDOFF.md" and len(names) == 3 and "untracked cap" in errors[0]


def test_two_jobs_get_separate_backup_folders(dirty_repo, monkeypatch):
    dests = []
    real = ask.snapshot_uncommitted
    monkeypatch.setattr(ask, "snapshot_uncommitted", lambda cwd, dest, errors: dests.append(dest) or real(cwd, dest, errors))
    monkeypatch.setattr(ask, "_ask", lambda *a: {"ok": True, "response": "done"})
    ask.ask("p", cwd=str(dirty_repo), edits=True)
    ask.ask("p", cwd=str(dirty_repo), edits=True)
    assert dests[0] != dests[1] and not dests[0].exists() and not dests[1].exists()


def test_a_snapshot_failure_never_fails_the_job(dirty_repo, monkeypatch):
    monkeypatch.setattr(ask, "snapshot_uncommitted", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(ask, "_ask", lambda *a: {"ok": True, "response": "done"})
    out = ask.ask("p", cwd=str(dirty_repo), edits=True)
    assert out["ok"] and "disk full" in out["snapshot_error"]


def test_a_read_only_job_takes_no_snapshot(dirty_repo, monkeypatch):
    monkeypatch.setattr(ask, "snapshot_uncommitted", lambda *a: pytest.fail("snapshot on a read-only job"))
    monkeypatch.setattr(ask, "_ask", lambda *a: {"ok": True, "response": "done"})
    assert ask.ask("p", cwd=str(dirty_repo))["ok"]


def test_the_rules_block_says_denied_means_stop():
    text = (REPO / "features/antigravity/rules-block.md").read_text()
    assert "never reach the same effect another way" in text and "Never revert changes" in text


def test_the_rules_block_forbids_shell_wrappers_and_filler():
    # 11-29: Sonnet-in-agy wrapped commands in `bash -c` and ran a bare `true`; each denial ended the run
    text = (REPO / "features/antigravity/rules-block.md").read_text()
    assert "never wrap it in `bash -c` or `sh -c`" in text
    assert " date true`" in text  # `true` is allowed since #432, so it's listed, not called filler
    assert "never `git -C`" in text  # spore's 11-29 job died on `git -C <dir> rev-parse`


# --- 11-29: a review must read the files it was given (gpt-oss reviewed a diff it never opened) ---

def read_step(idx, state, path, tool="view_file"):
    return {"event": "step_update", "step_update": {"step_index": idx, "step_type": "tool", "tool_name": tool,
                                                    "state": state,
                                                    "tool_info": {"parameters": {"AbsolutePath": path}}}}


def test_read_paths_lists_files_read_and_catted(tmp_path):
    events = [read_step(1, "DONE", "/opt/proj/x/brief.md"),
              read_step(2, "ERROR", "/opt/proj/x/missing.md"),
              {"event": "step_update", "step_update": {"step_index": 3, "step_type": "tool",
                                                       "tool_name": "run_command", "state": "DONE",
                                                       "tool_info": {"parameters": {"CommandLine": "cat /opt/proj/x/diff.patch"}}}},
              result("looks fine")]
    out, _ = run(tmp_path, events)
    assert out["read_paths"] == ["/opt/proj/x/brief.md", "/opt/proj/x/diff.patch"]


def test_read_paths_resolve_relative_and_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", "/home/someone")
    steps = [{"tool_name": "view_file", "state": "DONE", "tool_info": {"parameters": {"AbsolutePath": "notes/a.md"}}},
             {"tool_name": "run_command", "state": "DONE",
              "tool_info": {"parameters": {"CommandLine": "sed -n 1,40p '~/.cache/sim/tasks.yml'"}}},
             {"tool_name": "run_command", "state": "DONE", "tool_info": {"parameters": {"CommandLine": "ls -la"}}}]
    assert ask._read_paths(steps, str(tmp_path)) == sorted(
        [f"{tmp_path}/notes/a.md", "/home/someone/.cache/sim/tasks.yml"])


def test_read_paths_skip_metadata_unfinished_and_keep_quoted(tmp_path):
    # Codex review of the first version, 11-29
    def cmd(line, state="DONE"):
        return {"tool_name": "run_command", "state": state, "tool_info": {"parameters": {"CommandLine": line}}}
    steps = [cmd("ls -l /tmp/task.diff"), cmd("stat /tmp/b.md"),
             {"tool_name": "view_file", "state": "RUNNING", "tool_info": {"parameters": {"AbsolutePath": "/tmp/c.md"}}},
             cmd("cat '/tmp/review files/task.diff'")]
    assert ask._read_paths(steps, str(tmp_path)) == ["/tmp/review files/task.diff"]


def test_edits_job_writes_and_cleans_surface_clearance_json(tmp_path, monkeypatch):
    import stat as _stat
    seen = {}

    def fake_run(cmd, cwd=None, capture_output=True, text=False, timeout=None, env=None, stdin=None, **kw):
        if env is None:  # git helper calls (snapshot) pass no env; only the agy launch does
            empty = "" if text else b""
            return subprocess.CompletedProcess(cmd, 0, stdout=empty, stderr=empty)
        clear_path = env.get("AGY_SURFACE_CLEAR")
        seen["env_path"] = clear_path
        if clear_path:
            p = Path(clear_path)
            seen["mode"] = _stat.S_IMODE(p.stat().st_mode)
            seen["payload"] = json.loads(p.read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(result("ok")) + "\n", stderr="")

    monkeypatch.setattr(ask.subprocess, "run", fake_run)
    monkeypatch.setattr(ask.shutil, "which", lambda name, path=None: "/usr/bin/agy")
    monkeypatch.setenv("AGY_SURFACE_CLEAR", "/tmp/caller-injected-clear.json")

    out = ask.ask("edit", cwd=str(tmp_path), edits=True)
    assert out["ok"]
    assert seen["env_path"] is not None
    assert seen["env_path"] != "/tmp/caller-injected-clear.json"
    assert not Path(seen["env_path"]).exists()
    assert seen["mode"] == 0o400
    assert seen["payload"]["root"] == os.path.realpath(tmp_path)
    assert seen["payload"]["status"] == "CALLER-CLEARED"
    assert isinstance(seen["payload"]["ts"], int)

    seen.clear()
    out_ro = ask.ask("read", cwd=str(tmp_path), edits=False)
    assert out_ro["ok"]
    assert seen["env_path"] is None

    seen.clear()
    out_unjailed = ask.ask("edit", agy_bin="/usr/bin/agy", cwd=str(tmp_path), edits=True)
    assert out_unjailed["ok"]
    assert seen["env_path"] is None


@pytest.mark.parametrize("limit", [5, None])
def test_tool_step_limit(tmp_path, limit):
    import time

    script = tmp_path / "agy"
    script.write_text(f"""#!{sys.executable}
import json, time
def emit(**step):
    print(json.dumps(dict(event="step_update", step_update=step)), flush=True)

emit(step_type="text", text_delta="early findings")
for i in range(30):
    for state in ("RUNNING", "DONE"):
        emit(step_type="tool", step_index=i, tool_name="read_file", state=state)
    time.sleep(0.05)
print({json.dumps(result("complete"))!r})
""")
    script.chmod(0o755)
    start = time.monotonic()
    out = ask.ask("p", agy_bin=str(script), cwd=str(tmp_path), max_tool_steps=limit)
    if limit is None:
        assert out["ok"] and out["response"] == "complete"
        assert out["tools"] == {"read_file": 30}
    else:
        assert time.monotonic() - start < 1.5
        assert not out["ok"]
        assert out["error"] == "agy used more than 5 tool steps; stopped. Ask a narrower question."
        assert out["partial_response"] == "early findings"
        assert out["tools"] == {"read_file": 6}
