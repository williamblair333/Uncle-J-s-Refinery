"""q47: regression tests for five more past incidents that had no control (from the incident-controls audit).

Same rules as tests/test_past_incidents.py: each test reproduces the failure's shape, and its helper takes the
file's text so the same check can run against the pre-fix revision (the red runs recorded in the PR).
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STUBS = "".join(f'{h}() {{ echo "{h.upper()}: $*"; }}\n'
                for h in ("step", "ok", "bad", "warn", "hint", "na", "info", "record_fail"))


def _bash_function(text, name):
    return re.search(rf"^{name}\(\) {{\n.*?^}}\n", text, re.S | re.M).group(0)


def _path_without(tmp_path, *missing):
    bin_dir = tmp_path / ("bin-without-" + "-".join(missing))
    bin_dir.mkdir(exist_ok=True)
    for d in os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep):
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            src, dst = os.path.join(d, name), bin_dir / name
            if name in missing or dst.exists() or os.path.isdir(src) or not os.access(src, os.X_OK):
                continue
            dst.symlink_to(src)
    return str(bin_dir)


# 1. HANDOFF "2026-06-17 — fix(dreaming): unblock synthesis — ARG_MAX, string-observation crash, notify abort":
#    100 Langfuse traces went to the formatter as an exported env var (E2BIG: "Argument list too long"), and a
#    trace whose observations were plain strings crashed it (`'str' object has no attribute 'get'`).
def run_dream_formatter(dream_text, tmp_path):
    segment = re.search(r"^# ── Format traces for synthesizer.*?(?=^# ── Invoke dream-synthesizer)", dream_text,
                        re.S | re.M).group(0)
    traces = {"data": [{"sessionId": f"s{i}", "timestamp": "2026-06-17T00:00:00Z", "input": "x" * 4000,
                        "output": "y" * 4000,
                        "observations": ["a plain string observation",
                                         {"type": "SPAN", "name": f"tool{i}"}]} for i in range(100)]}
    data = tmp_path / "traces.json"
    data.write_text(json.dumps(traces))  # ~800 KB, far over the 128 KB a single env string may hold
    script = (f"set -euo pipefail\n{STUBS}VENV_PY={sys.executable}\nTRACE_COUNT=100\n"
              f'TRACES_JSON="$(cat {data})"\n{segment}\nprintf "%s" "$FORMATTED"\n')
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)


def test_dream_formatter_handles_large_traces_and_string_observations(tmp_path):
    out = run_dream_formatter((REPO / "features/dreaming/dream.sh").read_text(encoding="utf-8"), tmp_path)
    assert out.returncode == 0, out.stderr[-400:]
    assert out.stdout.count("--- Session ") == 30
    assert "Tools used: tool0" in out.stdout


# 2. HANDOFF "2026-06-16 — fix(pin-canary): direct Python call, no Claude Code session required": the unattended
#    canary pin went through `claude -p`, where MCP tools never load, so it could not work from cron.
def run_pin_canary(script_text, tmp_path):
    proj = tmp_path / "proj"
    (proj / "scripts").mkdir(parents=True)
    (proj / ".venv/bin").mkdir(parents=True)
    home = tmp_path / "home"
    home.mkdir()
    (proj / "scripts/pin-canary.sh").write_text(script_text)
    # stand-in venv python: does what capture_canary() does (writes the canary) when the script asks for it
    (proj / ".venv/bin/python").write_text(
        "#!/bin/sh\nbody=$(cat)\ncase \"$body\" in *capture_canary*)\n"
        "  mkdir -p \"$HOME/.code-index\" && echo '{}' > \"$HOME/.code-index/embed_canary.json\"\n"
        "  echo 'Canary pinned: stub'; exit 0;;\nesac\nexit 3\n")
    (proj / ".venv/bin/python").chmod(0o755)
    env = {**os.environ, "HOME": str(home), "PATH": _path_without(tmp_path, "claude")}
    out = subprocess.run(["bash", str(proj / "scripts/pin-canary.sh")], capture_output=True, text=True,
                         timeout=60, env=env, cwd=proj)
    return out, (home / ".code-index/embed_canary.json").exists()


def test_canary_pins_with_no_claude_binary_or_session(tmp_path):
    out, pinned = run_pin_canary((REPO / "scripts/pin-canary.sh").read_text(encoding="utf-8"), tmp_path)
    assert out.returncode == 0, out.stderr[-300:]
    assert pinned


# 3. HANDOFF "2026-06-16 — fix(healthcheck): eliminate install.sh re-run loop", item 1: with every MCP server
#    "down" (they only show Connected inside a session) health offered `run: install.sh --auto-register`, which a
#    `y` ran, and its `uv sync` reverted out-of-band packages. All-down must say "restart Claude Code", no `run:`.
def run_mcp_check_all_down(health_text, tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    listing = "".join(f"{n}: /bin/{n} - ✗ Failed to connect\n"
                      for n in ("context7", "duckdb", "jcodemunch", "jdatamunch", "jdocmunch", "serena"))
    (fake / "claude").write_text(f"#!/bin/sh\nprintf '%s' '{listing}'\n")
    (fake / "claude").chmod(0o755)
    script = STUBS + "sleep() { :; }\nREPO_ROOT=/r\n" + _bash_function(health_text, "check_mcp_connected") \
        + "check_mcp_connected\n"
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PATH": f"{fake}:/usr/bin:/bin"}).stdout


def test_all_servers_down_hints_a_restart_not_an_install(tmp_path):
    out = run_mcp_check_all_down((REPO / "healthcheck.sh").read_text(encoding="utf-8"), tmp_path)
    hints = [ln for ln in out.splitlines() if ln.startswith("HINT:")]
    assert hints and all("run:" not in h for h in hints), out
    assert any("restart Claude Code" in h for h in hints)


# 4. Same HANDOFF section, item 2: the three Langfuse checks offered a Docker install on hosts that never set
#    Langfuse up (on WSL that ran Docker's convenience script, which sleeps 20 s and aborts). Unconfigured = skip.
def run_langfuse_checks(health_text, tmp_path):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    (home / ".claude/settings.json").write_text(json.dumps({"env": {}}))  # no LANGFUSE_PUBLIC_KEY
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    (fake / "docker").write_text("""#!/bin/sh
case "$1 $2" in
    "ps -a"|"volume ls") exit 0 ;;
    *) echo "unexpected docker $*" >> "$HOME/unexpected"; exit 1 ;;
esac
""")
    (fake / "curl").write_text('#!/bin/sh\necho curl >> "$HOME/unexpected"\nexit 1\n')
    for tool in ("docker", "curl"):
        (fake / tool).chmod(0o755)
    checks = ("check_langfuse_compose", "check_langfuse_api", "check_langfuse_sdk")
    fns = "".join(_bash_function(health_text, n) for n in ("_langfuse_configured", "_langfuse_local", *checks))
    calls = "".join(f"{n}\n" for n in checks)
    script = STUBS + f"REPO_ROOT={tmp_path}/repo\nPY=python3\n" + fns + calls
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                          env={"HOME": str(home), "PATH": f"{fake}:/usr/bin:/bin", "LANGFUSE_LOCAL": "auto"})


def test_langfuse_checks_skip_when_langfuse_was_never_set_up(tmp_path):
    out = run_langfuse_checks((REPO / "healthcheck.sh").read_text(encoding="utf-8"), tmp_path)
    assert "BAD" not in out.stdout and "HINT" not in out.stdout and "RECORD_FAIL" not in out.stdout, out.stdout
    assert out.returncode == 0 and not out.stderr, out.stderr
    assert not (tmp_path / "home" / "unexpected").exists()
    assert "NA: Langfuse compose not set up on this host" in out.stdout
    assert "NA: Langfuse API not set up on this host" in out.stdout
    assert "OK: Langfuse not configured — skipping" in out.stdout


# 5. HANDOFF "2026-08-28 — the 07:00 alert was crying wolf nightly; cron ordering fixed": auto-maintain commits at
#    ~03:05, after the 01:00/01:30 reindex crons, so every commit sat un-indexed through the 07:00 healthcheck and
#    paged 20 nights running. It must re-index both stacks itself, after its last committing step, non-fatally.
def reindex_after_commits(text):
    lines = text.splitlines()
    code = [(i, ln.split("#", 1)[0]) for i, ln in enumerate(lines)]
    commit_steps = [i for i, c in code if "uv-lock-pr.py" in c or re.search(r"\bgit\b.*\bcommit\b", c)]
    calls = {}
    for name in ("jcodemunch-reindex.sh", "jdocmunch-reindex.sh"):
        hits = [(i, c) for i, c in code if name in c and "bash" in c]
        calls[name] = hits
    problems = []
    for name, hits in calls.items():
        if not hits:
            problems.append(f"{name} never run")
            continue
        last = max(i for i, _ in hits)
        if commit_steps and last < max(commit_steps):
            problems.append(f"{name} runs before the last committing step")
        if not any(re.match(r"\s*(if|elif)\b", c) or "||" in c for _, c in hits):
            problems.append(f"{name} failure would be fatal")
    return problems


def test_auto_maintain_reindexes_what_it_committed():
    assert reindex_after_commits((REPO / "scripts/auto-maintain.sh").read_text(encoding="utf-8")) == []
