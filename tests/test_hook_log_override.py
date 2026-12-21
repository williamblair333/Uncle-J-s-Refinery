"""Exercise log routing in a disposable checkout, including script-relative defaults."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PER_HOOK = {
    "surface-write-guard": "SURFACE_GUARD_LOG",
    "delete-guard": "DELETE_GUARD_LOG",
    "publish-guard": "PUBLISH_GUARD_LOG",
    "ram-gate": "RAM_GATE_LOG",
    "stall-guard": "STALL_GUARD_LOG",
    "pipe-to-shell-guard": "PIPE_GUARD_LOG",
}
COMMANDS = {
    "surface-write-guard": "echo hi > /example/CLAUDE.md",
    "token-guard": "rm /example/hooks/example.sh",
    "credential-guard": "ls /root",
    "grep-guard": "rg -g '*.py' foo .",
}
# The guards refuse to run without the files they load, so the checkout needs them too.
LIBRARIES = {
    "surface-write-guard": ["pre-mortem-guard/write-targets.bash"],
    "edit-surface-guard": ["discipline/test-module.bash", "pre-mortem-guard/clearance.bash"],
}
PYTHON = {
    "session_edit_guard": "import session_edit_guard as g; g.decide = lambda *a: 'deny'; g.main()",
    "preflight_gate": "import preflight_gate as g; g.deny('deny', 'routing', 'test')",
    "dcup_guard": "import dcup_guard as g; g._log('BLOCKED dcup-guard')",
}
WRITERS = sorted(set(PER_HOOK) | set(COMMANDS) | set(PYTHON) |
                 {"edit-surface-guard", "delegate-trouble"})


def prepare(repo, name):
    if name in PYTHON:
        folder = "features/dcup" if name == "dcup_guard" else "scripts"
        rel = Path(folder) / (name + ".py")
    else:
        group = "pre-mortem-guard" if name in ("surface-write-guard", "token-guard") else "discipline"
        rel = Path("hooks", group, name + ".sh")
    script = repo / rel
    script.parent.mkdir(parents=True)
    source = (ROOT / rel).read_text()
    if name == "surface-write-guard":
        # This guard alone probes fixed roots even when UNCLE_J_PROJ_ROOT is set.
        source = source.replace("for _cand in /opt/proj /c/opt/proj", f'for _cand in "{repo.parent}"')
    for library in LIBRARIES.get(name, []):
        link = repo / "hooks" / library
        link.parent.mkdir(exist_ok=True)
        link.symlink_to(ROOT / "hooks" / library)
    script.write_text(source)
    if name in PYTHON:
        return [sys.executable, "-c", PYTHON[name]], script.parent
    if name in PER_HOOK and name != "surface-write-guard":
        # Force a refusal from the wrapper's judge without depending on host RAM etc.
        judge = script.with_name(name.replace("-", "_") + ".py")
        if name == "ram-gate":
            judge = repo / "scripts/ram_gate.py"
            judge.parent.mkdir()
        judge.write_text(f"import sys\nprint('{name}: refused', file=sys.stderr)\nsys.exit(2)\n")
    return ["bash", str(script)], repo.parent


@pytest.mark.parametrize("name,mode", [
    (name, mode) for name in WRITERS for mode in ("default", "shared", "unwritable")
] + [(name, "specific") for name in PER_HOOK] + [
    ("delegate-trouble", "state"), ("credential-guard", "relative"), ("token-guard", "rotate"),
])
def test_hook_log(tmp_path, name, mode):
    repo = tmp_path / "Uncle-J-s-Refinery"
    state = repo / "state"
    state.mkdir(parents=True)
    command, cwd = prepare(repo, name)
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "UNCLE_J_PROJ_ROOT": str(tmp_path)}
    trouble = name == "delegate-trouble"
    default = state / ("delegate-trouble.jsonl" if trouble else "hook-blocks.log")
    shared = tmp_path / "agent logs" / "custom.log"
    shared.parent.mkdir()
    expected = default
    if mode != "default":
        expected = shared
        env["UJ_HOOK_LOG"] = str(shared)
    if mode == "specific":
        expected = tmp_path / "specific.log"
        env[PER_HOOK[name]] = str(expected)
    if mode == "relative":
        expected = cwd / "relative.log"
        env["UJ_HOOK_LOG"] = expected.name
    if mode == "rotate":
        shared.write_text("previous record\n")
        env["HOOK_LOG_MAX_BYTES"] = "1"
    marks = expected.parent
    if mode == "state":
        marks = tmp_path / "marks"
        env["UJ_HOOK_STATE_DIR"] = str(marks)
    if trouble:
        expected = marks / "delegate-trouble.jsonl"
        if mode == "shared":
            shared.write_text("BLOCKED example\n")
    if mode == "unwritable":
        expected.mkdir()  # Opening a directory for append fails even as root.

    payload = {"session_id": "routing", "cwd": str(tmp_path), "tool_name": "Bash",
               "tool_input": {"command": COMMANDS.get(name, "example")}}
    if name == "edit-surface-guard":
        payload.update(tool_name="Edit", tool_input={"file_path": "/example/CLAUDE.md"})
    if trouble:
        payload.update(tool_name="mcp__delegate__ask_codex",
                       tool_response={"error": "backend_unreachable", "detail": "offline"})

    def run(*args):
        return subprocess.run([*command, *args], cwd=cwd, env=env, input=json.dumps(payload),
                              capture_output=True, text=True, timeout=20)

    result = run()
    assert result.returncode == (2 if name in PER_HOOK and name != "surface-write-guard" else 0), result.stderr
    if mode != "default":
        assert not list(state.iterdir())
    if mode == "unwritable":
        return
    if mode == "specific":
        assert not shared.exists()
    assert expected.is_file(), result
    if mode == "rotate":
        archive, = shared.parent.glob("custom.log.*")
        assert archive.read_text() == "previous record\n"
    if trouble:
        record = json.loads(expected.read_text())
        assert record["error"] == "backend_unreachable"
        calls = tmp_path / "calls.jsonl"
        calls.write_text(json.dumps({"ts": record["ts"] + 1, "backend": "codex", "ok": True}) + "\n")
        env["DELEGATE_LOG_FILE"] = str(calls)
        recovered = run("--recovered")
        assert recovered.returncode == 0
        assert "is working again" in json.loads(recovered.stdout)["hookSpecificOutput"]["additionalContext"]
        if mode == "shared":
            assert shared.read_text() == "BLOCKED example\n"
        assert list((marks / "delegate-trouble-notified").iterdir())
    else:
        assert "BLOCKED" in expected.read_text()
