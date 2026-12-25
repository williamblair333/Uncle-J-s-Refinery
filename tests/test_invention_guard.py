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
    alwt = proj / "worktrees/al-wt"      # QF names anatomy-lab worktrees al-*
    qfwt = proj / "worktrees/qf-wt"      # any other repo's worktree
    for directory in (figures, inventions, worktree / "inventions", proj / "other/inventions",
                      alwt / "inventions", alwt / "figures", qfwt / "docs"):
        directory.mkdir(parents=True)
    (inventions / "secret.txt").touch()
    (figures / "link").symlink_to("../inventions/secret.txt")
    (figures / "repo-link").symlink_to("..", target_is_directory=True)
    roots_file = tmp_path / "roots.txt"
    roots_file.write_text(f"# Protected roots\n\n{inventions}\n{proj}/worktrees/anatomy-lab*/inventions\n"
                          f"{proj}/worktrees/al-*/inventions\n")
    return roots_file, {"repo": repo, "proj": proj, "figures": figures, "worktree": worktree,
                        "alwt": alwt, "qfwt": qfwt}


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
    # anatomy-lab worktrees named al-* (12-12 gap): path checks and Bash both deny.
    ("Read", {"file_path": "{alwt}/inventions/fig/SOURCE.md"}, "{proj}", "R2"),
    ("Grep", {"path": "{alwt}/inventions"}, "{proj}", "R2"),
    ("Bash", {"command": "cat {alwt}/inventions/fig/SOURCE.md"}, "{proj}", "R2"),
    ("Bash", {"command": "cat inventions/fig/SOURCE.md"}, "{alwt}", "R2"),
    # The accepted cost: an al-* worktree is an ancestor of its inventions/, like the main checkout.
    ("Grep", {}, "{alwt}", "R5"),
]

# Every command on the line counts, in the folder it runs in (12-25: only the first one did).
DENIES += [("Bash", {"command": command}, "{figures}", rule) for command, rule in [
    ("ls /tmp; grep -r foo {proj}", "R5"),
    ("ls /tmp\nrg foo {proj}", "R5"),
    ("cd {repo} && grep -rn foo .", "R5"),
    ("cd {proj} && cd anatomy-lab && rg foo", "R5"),
    ("cd {repo} && cat inventions/secret.txt", "R2"),
    ("cd {repo} && ls inventions", "R2"),
    ("(cd /tmp; ls); rg foo {proj}", "R5"),
    ("timeout 20 rg foo {proj}", "R5"),
    ("command grep -r foo {proj}", "R5"),
    ("time nohup rg foo {proj}", "R5"),
    ("if true; then rg foo {proj}; fi", "R5"),
    ("bash -c 'rg foo {proj}'", "R5"),
    ("echo \"$(grep -rn 'a b' {proj})\"", "R5"),
    ("echo `rg foo {proj}`", "R5"),
    ("cd {repo}; echo $(rg foo); cd /tmp", "R5"),
    ("n=$(cd {repo} && grep -rc foo . | wc -l)", "R5"),
    ("ls $(echo $(rg foo {proj}))", "R5"),
    ("ls 2>/dev/null && rg foo {proj} 2>/dev/null", "R5"),
    ("echo it's; rg foo {proj}", "R5"),
    ("cat <<< EOF\nrg foo {proj}", "R5"),
    ("x=$((1<<n))\nrg foo {proj}", "R5"),
    ("echo '<<EOF'\nrg foo {proj}", "R5"),
    ("cat <<EOF\n$(rg foo {proj})\nEOF", "R5"),
    ("bash <<'EOF'\nrg foo {proj}\nEOF", "R5"),
    ("cat <<EOF\ntext\nEOF\nrg foo {proj}", "R5"),
    ("cat <<A <<B\ntext\nA\nmore\nB\nrg foo {proj}", "R5"),
    ("eval \"rg foo {proj}\"", "R5"),
    ("function f {{ rg foo {proj}; }}; f", "R5"),
    ("f() {{ rg foo {proj}; }}; f", "R5"),
]]

ALLOWS = [
    ("Bash", {"command": "(cd {repo}; ls); rg foo"}, "{figures}"),
    ("Bash", {"command": "cat a.txt | rg foo"}, "{proj}"),
    ("Bash", {"command": "cd {figures}; echo $(rg foo); cd {proj}"}, "{figures}"),
    ("Bash", {"command": "echo '$(' ; echo ')' '`'"}, "{figures}"),
    ("Bash", {"command": "cd {figures} && rg foo > {proj}/out.txt"}, "{proj}"),
    ("Bash", {"command": "cat > n.md <<'EOF'\nrg foo {proj}\nEOF\nls"}, "{proj}"),
    ("Bash", {"command": "echo 'then; rg foo {proj}'"}, "{figures}"),
    ("Bash", {"command": "cat > n.md <<'EOF'\n$(rg foo {proj})\nEOF"}, "{figures}"),
    ("Bash", {"command": "git commit -F - <<EOF\nrg foo {proj}\nEOF"}, "{figures}"),
    ("Bash", {"command": "cd a; cd b; cd ../c; ls"}, "{figures}"),
    ("Bash", {"command": "cat > run-1.sh <<'EOF'\nrg foo {proj}\nEOF"}, "{figures}"),
    ("Bash", {"command": "cd {proj} && ls && echo done"}, "{figures}"),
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
    # False-positive controls for the al-* root.
    ("Read", {"file_path": "{alwt}/figures/a.txt"}, "{proj}"),
    ("Grep", {"path": "{alwt}/figures"}, "{proj}"),
    # Regression guard: other repos' worktrees stay searchable (a worktrees/* root would deny these).
    ("Grep", {}, "{qfwt}"),
    ("Bash", {"command": "grep -r foo ."}, "{qfwt}"),
    ("Bash", {"command": "rg foo"}, "{qfwt}"),
    ("mcp__jcodemunch__index_folder", {"path": "{qfwt}"}, "{proj}"),
]


REAL_ROOTS = Path(__file__).resolve().parents[1] / "config/invention-roots.txt"


@pytest.mark.parametrize("path", [
    "/opt/proj/anatomy-lab/inventions/fig/SOURCE.md",
    "/opt/proj/worktrees/anatomy-lab-x/inventions/fig/SOURCE.md",
    "/opt/proj/worktrees/al-x/inventions/fig/SOURCE.md",
])
def test_shipped_roots_cover_every_anatomy_lab_worktree_pattern(path):
    call = {"tool_name": "Read", "tool_input": {"file_path": path}, "cwd": "/"}
    deny, rule, _ = guard.decide(call, guard.load_roots(REAL_ROOTS))
    assert deny and rule == "R2"


@pytest.mark.parametrize("cwd", ["/opt/proj/worktrees/qf-x", "/opt/proj/worktrees/fix-anything"])
def test_shipped_roots_leave_other_worktrees_searchable(cwd):
    call = {"tool_name": "Grep", "tool_input": {"pattern": "x"}, "cwd": cwd}
    assert guard.decide(call, guard.load_roots(REAL_ROOTS))[0] is False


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


LATENCY_LIMIT_MS = 5


def p95_cpu_ms(layout, decide, calls=200):
    """CPU time, not wall time: a busy CI runner must not fail this, only a slower guard."""
    roots = guard.load_roots(layout[0])
    cases = [(*case, True) for case in DENIES]
    cases.extend((*case, None, False) for case in ALLOWS)
    times = []
    for index in range(calls):
        name, inputs, cwd, rule, denied = cases[index % len(cases)]
        call = payload(layout, name, inputs, cwd)
        started = time.process_time()
        decision = decide(call, roots)
        times.append((time.process_time() - started) * 1000)
        assert decision[:2] == (denied, rule)
    p95 = sorted(times)[math.ceil(len(times) * 0.95) - 1]
    print(f"In-process CPU time (n={calls}): p50={median(times):.3f} ms p95={p95:.3f} ms")
    return p95


def test_latency(layout):
    assert p95_cpu_ms(layout, guard.decide) < LATENCY_LIMIT_MS


def test_latency_limit_catches_a_slow_guard(layout):
    def slowed(call, roots):
        until = time.process_time() + 0.010
        while time.process_time() < until:
            pass
        return guard.decide(call, roots)

    assert p95_cpu_ms(layout, slowed, calls=40) > LATENCY_LIMIT_MS


LAB = "/opt/proj/anatomy-lab"
QF = "/opt/proj/Uncle-J-s-Refinery/scripts/qf_approver"


def real_payload(tool, cwd=LAB, **inputs):
    return json.dumps({"tool_name": tool, "tool_input": inputs, "cwd": cwd, "session_id": "test-approved-roots"})


@pytest.mark.parametrize("command", [
    f"python3 {QF}/send.py memweave a3f09c21be47 attorney --repo {LAB}",
    f"python3 {QF}/approve.py snapshot memweave",
])
def test_shipped_roots_still_allow_the_wrappers(command):
    # qf-send and qf-approve read approved/ as programs; the tool call names no protected path (manager 12-12).
    assert run_hook(real_payload("Bash", command=command), REAL_ROOTS) is None


@pytest.mark.parametrize("path", [
    f"{LAB}/approved/memweave/a3f09c21be47/memweave.html",
    "/opt/proj/worktrees/al-x/approved/memweave/a3f09c21be47/memweave.html",
    "/opt/proj/worktrees/anatomy-lab-x/approved/memweave/a3f09c21be47/memweave.html",
])
def test_shipped_roots_deny_reading_approved_snapshots(path):
    assert run_hook(real_payload("Read", file_path=path), REAL_ROOTS)
    assert run_hook(real_payload("Bash", command=f"cat {path}"), REAL_ROOTS)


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


@pytest.mark.parametrize("tool", ["Read", "Bash"])
@pytest.mark.parametrize("path", [
    "/home/bill/qf-handoff/attorney/x/abc/sheet.html",
    # q80 r2: setup --undo / --archive-handoff move copies here; the archive is guarded the same way.
    "/home/bill/qf-handoff-archive/20261214T054159.1/attorney/x/abc/sheet.html",
    "/home/bill/qf-handoff-archive/20261214T054159.1.sha256",
])
def test_shipped_roots_deny_handoff(tool, path):
    inputs = {"file_path": path} if tool == "Read" else {"command": f"cat {path}"}
    call = {"tool_name": tool, "tool_input": inputs, "cwd": "/"}
    deny, rule, _ = guard.decide(call, guard.load_roots(REAL_ROOTS))
    assert deny and rule == "R2"


def test_very_many_cds_are_refused_quickly(layout):
    start = time.perf_counter()
    reason = run_hook(json.dumps(payload(layout, "Bash", {"command": "cd abc; " * 5000 + "ls"})), layout[0])
    assert "internal error (ValueError)" in reason
    assert time.perf_counter() - start < 4
