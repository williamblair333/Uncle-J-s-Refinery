"""Exercise the invention guard through the Claude Code hook protocol."""

import importlib.util
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import time

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks/guardrails/invention-guard.py"
PARSE_REASON = (
    "invention-guard could not parse the tool call; to bypass deliberately: "
    "touch ~/.config/uj-guards/disabled/invention-guard"
)
SPEC = importlib.util.spec_from_file_location("invention_guard", HOOK)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


@pytest.fixture
def layout(tmp_path):
    proj = tmp_path / "proj"
    repo = proj / "anatomy-lab"
    figures = repo / "figures"
    inventions = repo / "inventions"
    worktree = proj / "worktrees/anatomy-lab-wt"
    for directory in (figures, inventions, worktree / "inventions", proj / "other/inventions"):
        directory.mkdir(parents=True)
    (inventions / "secret.txt").touch()
    (figures / "link").symlink_to("../inventions/secret.txt")
    (figures / "repo-link").symlink_to("..", target_is_directory=True)
    roots_file = tmp_path / "roots.txt"
    roots_file.write_text(f"# Protected roots\n\n{inventions}\n{proj}/worktrees/anatomy-lab*/inventions\n")
    return roots_file, {"repo": repo, "proj": proj, "figures": figures, "worktree": worktree}


def expand(value, paths):
    if isinstance(value, dict):
        return {key: expand(child, paths) for key, child in value.items()}
    if isinstance(value, list):
        return [expand(child, paths) for child in value]
    return value.format_map(paths) if isinstance(value, str) else value


def payload(layout, name, inputs, cwd="{proj}"):
    paths = layout[1]
    return expand({"tool_name": name, "tool_input": inputs, "cwd": cwd,
                   "session_id": "test-invention-guard"}, paths)


def run_hook(stdin, roots_file):
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=stdin, text=True,
        capture_output=True, timeout=5,
        env={**os.environ, "INVENTION_ROOTS_FILE": str(roots_file)},
    )
    assert result.returncode == 0, result.stderr
    if not result.stdout:
        return None
    output = json.loads(result.stdout)
    reason = output["hookSpecificOutput"]["permissionDecisionReason"]
    assert output == {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}
    return reason


DENIES = [
    ("Read", {"file_path": "{repo}/inventions/secret.txt"}, "{proj}", "R2"),
    ("Edit", {"file_path": "inventions/secret.txt"}, "{repo}", "R2"),
    ("Write", {"file_path": "{figures}/link"}, "{proj}", "R2"),
    ("Read", {"file_path": "../inventions/secret.txt"}, "{figures}", "R2"),
    ("MultiEdit", {"file_path": "{repo}/inventions/multi.txt"}, "{proj}", "R2"),
    ("NotebookEdit", {"notebook_path": "{repo}/inventions/book.ipynb"}, "{proj}", "R2"),
    ("Grep", {"path": "{repo}/inventions"}, "{proj}", "R2"),
    ("Grep", {"path": "{proj}"}, "{proj}", "R5"),
    ("Grep", {}, "{repo}", "R5"),
    ("Glob", {"path": "{repo}", "pattern": "**/inventions/**"}, "{proj}", "R5"),
    ("Glob", {"path": "{figures}/repo-link"}, "{proj}", "R5"),
    ("Bash", {"command": "cat inventions"}, "{repo}", "R4"),
    ("Bash", {"command": "cat inventions/x"}, "{repo}", "R2"),
    ("Bash", {"command": "cd /tmp && cat {repo}/inventions/x"}, "{proj}", "R2"),
    ("Bash", {"command": "cat anatomy-lab*/inventions/x"}, "{proj}", "R3"),
    ("Bash", {"command": "grep -r foo {proj}"}, "{figures}", "R5"),
    ("Bash", {"command": "A=1 sudo -u root nice -n 2 rg foo"}, "{repo}", "R5"),
    ("Bash", {"command": "grep --recursive -- foo {proj}"}, "{figures}", "R5"),
    ("Bash", {"command": "rg -g '*.py' foo"}, "{repo}", "R5"),
    ("Bash", {"command": "find -name '*.txt'"}, "{repo}", "R5"),
    ("Bash", {"command": "fd --base-directory {proj} foo"}, "{figures}", "R5"),
    ("Bash", {"command": "tar cf /tmp/files.tar ."}, "{repo}", "R5"),
    ("Bash", {"command": "zip -r /tmp/files.zip {proj}"}, "{figures}", "R5"),
    ("Bash", {"command": "F={repo}/inventions/x; cat \"$F\""}, "{proj}", "R2"),
    ("Bash", {"command": "cat --source=local:anatomy-lab*/inventions/x'"}, "{proj}", "R3"),
    ("Read", {"file_path": "{worktree}/inventions/x"}, "{proj}", "R2"),
    ("mcp__jcodemunch__index_folder", {"path": "{repo}"}, "{proj}", "R5"),
    ("mcp__jcodemunch__search_symbols", {"options": [{"repo": "./worktrees"}]}, "{proj}", "R5"),
    ("Bash", {"command": "rg foo {proj} -- -g '!**/inventions/**'"}, "{proj}", "R5"),
    ("Bash", {"command": "find {proj} -name x; grep -r --exclude-dir=inventions foo ."}, "{proj}", "R5"),
    ("mcp__example__read", {"options": [{"paths": ["{figures}/link"]}]}, "{proj}", "R2"),
    ("Read", {"file_path": "{figures}/a.txt"}, "{repo}/inventions", "R1"),
    ("SendMessage", {"message": "hello"}, "{repo}/inventions", "R1"),
]

ALLOWS = [
    ("Read", {"file_path": "{figures}/a.txt"}, "{proj}"),
    ("Grep", {"path": "{figures}", "pattern": "{repo}/inventions/x"}, "{proj}"),
    ("Glob", {"pattern": "**/*.txt"}, "{figures}"),
    ("Bash", {"command": "ls {figures}"}, "{proj}"),
    ("Bash", {"command": "ls -R figures"}, "{repo}"),
    ("Bash", {"command": "rg foo {figures}"}, "{repo}"),
    ("Bash", {"command": "rg --files {figures}"}, "{repo}"),
    ("Bash", {"command": "find {proj} -name x -not -path '*/inventions/*'"}, "{proj}"),
    ("Bash", {"command": "find {proj} -name x ! -path '*/inventions/*'"}, "{proj}"),
    ("Bash", {"command": "find {proj} -path '*/inventions' -prune -o -name x"}, "{proj}"),
    ("Bash", {"command": "grep -r --exclude-dir=inventions foo {proj}"}, "{proj}"),
    ("Bash", {"command": "grep -r --exclude-dir '*inventions*' foo {proj}"}, "{proj}"),
    ("Bash", {"command": "rg -g '!**/inventions/**' foo {proj}"}, "{proj}"),
    ("Bash", {"command": "rg --glob '!**/inventions/**' foo {proj}"}, "{proj}"),
    ("Bash", {"command": "echo \"anatomy-lab inventions are local\""}, "{proj}"),
    ("SendMessage", {"message": "{repo}/inventions/x"}, "{proj}"),
    ("Agent", {"prompt": "{repo}/inventions/x"}, "{proj}"),
    ("Write", {"file_path": "{figures}/a.txt", "content": "{repo}/inventions/x"}, "{proj}"),
    ("mcp__delegate__ask_agy", {"prompt": "{repo}/inventions/x"}, "{proj}"),
    ("mcp__jcodemunch__search_text", {"path": "{figures}", "query": {"path": "{repo}"}}, "{proj}"),
    ("mcp__jcodemunch__search_text", {"repo": "."}, "/"),
    ("mcp__jcodemunch__search_text", {"repo": "bill/anatomy-lab"}, "/"),
    ("Read", {"file_path": "{proj}/other/inventions/x"}, "{proj}"),
]


@pytest.mark.parametrize("name,inputs,cwd,rule", DENIES)
def test_denies(layout, name, inputs, cwd, rule):
    reason = run_hook(json.dumps(payload(layout, name, inputs, cwd)), layout[0])
    assert reason and reason.startswith(f"invention-guard {rule} matched: ")


@pytest.mark.parametrize("name,inputs,cwd", ALLOWS)
def test_allows(layout, name, inputs, cwd):
    assert run_hook(json.dumps(payload(layout, name, inputs, cwd)), layout[0]) is None


def test_recursive_find_denial_explains_exclusions(layout):
    call = payload(layout, "Bash", {"command": "find {proj} -name x"})
    reason = run_hook(json.dumps(call), layout[0])
    assert reason and reason.startswith("invention-guard R5 matched: ")
    assert str(layout[1]["repo"]) in reason
    assert "Search a narrower root" in reason
    assert "-not -path" in reason
    assert "--exclude-dir=inventions" in reason


@pytest.mark.parametrize("stdin", ["{", "{}", "null", '{"tool_name":""}'])
def test_unparseable(layout, stdin):
    assert run_hook(stdin, layout[0]) == PARSE_REASON


@pytest.mark.parametrize("path,denied", [
    ("{repo}/figures/a.txt", True),
    ("{proj}/other/inventions/x", False),
])
def test_missing_roots(layout, path, denied):
    missing = layout[0].with_name("missing.txt")
    reason = run_hook(json.dumps(payload(layout, "Read", {"file_path": path})), missing)
    if denied:
        assert reason and str(missing) in reason
    else:
        assert reason is None


def test_latency(layout):
    roots = guard.load_roots(layout[0])
    cases = [(*case, True) for case in DENIES]
    cases.extend((*case, None, False) for case in ALLOWS)
    times = []
    for index in range(200):
        name, inputs, cwd, rule, denied = cases[index % len(cases)]
        call = payload(layout, name, inputs, cwd)
        started = time.perf_counter()
        decision = guard.decide(call, roots)
        times.append((time.perf_counter() - started) * 1000)
        assert decision[:2] == (denied, rule)
    p95 = sorted(times)[math.ceil(len(times) * 0.95) - 1]
    print(f"In-process latency (n=200): p50={median(times):.3f} ms p95={p95:.3f} ms")
    assert p95 < 5


def test_internal_error_denies_instead_of_failing_open(monkeypatch, capsys):
    # Claude Code treats a crashing PreToolUse hook (exit 1) as non-blocking, so a bug in
    # decide() must still print a deny, never fall through to "allowed".
    def boom(payload, roots):
        raise RuntimeError("bug")

    monkeypatch.setattr(guard, "decide", boom)
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps({"tool_name": "Read", "tool_input": {}})))
    guard.main()
    decision = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "internal error (RuntimeError)" in decision["permissionDecisionReason"]
    assert PARSE_REASON in decision["permissionDecisionReason"]
