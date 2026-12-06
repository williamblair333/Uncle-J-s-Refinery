"""q45: regression tests for five more past incidents that had no control (from the incident-controls audit).

Same rules as tests/test_past_incidents.py: each test reproduces the failure's shape, and its helper takes the
file's text so the same check can run against the pre-fix revision (the red runs recorded in the PR).
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _bash_function(text, name):
    return re.search(rf"^{name}\(\) {{\n.*?^}}\n", text, re.S | re.M).group(0)


def path_without(tmp_path, *missing):
    """A PATH directory holding every command on this host's PATH except `missing` (a host without flock/jq)."""
    bin_dir = tmp_path / "bin-without-" / "-".join(missing)
    bin_dir.mkdir(parents=True, exist_ok=True)
    for d in os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep):
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            src, dst = os.path.join(d, name), bin_dir / name
            if name in missing or dst.exists() or not os.access(src, os.X_OK) or os.path.isdir(src):
                continue
            dst.symlink_to(src)
    return str(bin_dir)


# 1. HANDOFF "2026-07-30 (session 3) — fix(jdocmunch): the nightly doc reindex was frozen": repo_locked() still
#    called `flock`, which isn't on every host. "command not found" is non-zero, so every repo whose lockfile merely
#    existed read as locked, the reindex skipped them all for good, and still printed Done.
def repo_locked_rc(script_text, tmp_path, held):
    import fcntl
    idx = tmp_path / "idx"
    idx.mkdir(exist_ok=True)
    lock = idx / "proj.json.lock"
    lock.write_text("")  # jdocmunch creates it O_CREAT and never unlinks it
    fn = _bash_function(script_text, "repo_locked")
    script = f'IDX={idx}\nPY={sys.executable}\nLOG={tmp_path}/log\n{fn}\nrepo_locked proj; echo "rc=$?"\n'
    holder = None
    if held:
        holder = os.open(lock, os.O_RDWR)
        fcntl.flock(holder, fcntl.LOCK_EX)
    try:
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                             env={**os.environ, "PATH": path_without(tmp_path, "flock")})
    finally:
        if holder is not None:
            os.close(holder)
    return int(re.search(r"rc=(\d+)", out.stdout).group(1))


def test_doc_reindex_lock_probe_needs_no_flock_binary(tmp_path):
    text = (REPO / "scripts/jdocmunch-reindex.sh").read_text(encoding="utf-8")
    assert repo_locked_rc(text, tmp_path, held=False) == 1  # an idle lockfile is not a lock
    assert repo_locked_rc(text, tmp_path, held=True) == 0   # a held one is


# 2. HANDOFF "2026-07-30 (session 2) — fix(platform): close the port's silent-failure gaps", finding 1-2: grep-guard
#    and edit-surface-guard parsed their payload with jq behind `2>/dev/null || true`; on a host without jq they
#    printed no decision, which Claude Code reads as allow (edit-surface-guard is documented fail-closed).
def run_without_jq(hook, payload, tmp_path):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return subprocess.run(["bash", str(REPO / "hooks/discipline" / hook)], input=json.dumps(payload),
                          capture_output=True, text=True, cwd=REPO, timeout=30,
                          env={**os.environ, "HOME": str(home), "PATH": path_without(tmp_path, "jq")})


GUARD_DENIALS = [
    ("grep-guard.sh", {"tool_name": "Bash", "tool_input": {"command": "cat scripts/referee.py"},
                       "cwd": str(REPO), "session_id": "incident-test"}),
    ("edit-surface-guard.sh", {"tool_name": "Write", "cwd": str(REPO), "session_id": "incident-test",
                               "tool_input": {"file_path": str(REPO / "hooks/discipline/x.sh"), "content": "x"}}),
]


# Both guards must use exit 2 to block the PreToolUse call when jq is missing.
@pytest.mark.parametrize("hook,payload", GUARD_DENIALS)
def test_guard_without_jq_blocks(hook, payload, tmp_path):
    out = run_without_jq(hook, payload, tmp_path)
    assert out.returncode == 2, out.stderr
    assert "jq" in out.stderr


def run_guard(hook, raw_input, tmp_path, jq_script=None):
    env = {**os.environ, "UNCLE_J_PROJ_ROOT": str(tmp_path)}
    if jq_script is not None:
        env["REAL_JQ"] = shutil.which("jq")
        fake_jq = tmp_path / "jq"
        fake_jq.write_text("#!/bin/sh\n" + jq_script + '\nexec "$REAL_JQ" "$@"\n')
        fake_jq.chmod(0o755)
        env["PATH"] = str(tmp_path) + os.pathsep + env["PATH"]
    return subprocess.run(["bash", str(REPO / "hooks/discipline" / hook)],
                          input=raw_input, capture_output=True, text=True,
                          cwd=REPO, timeout=30, env=env)


@pytest.mark.parametrize("hook,payload", GUARD_DENIALS)
@pytest.mark.parametrize("jq_script", [
    "exit 1",
    "exit 127",
    'if [ "$1" = "-r" ]; then exit 5; fi',
], ids=["exit-1", "exit-127", "field-read"])
def test_guard_jq_input_failure_blocks(hook, payload, jq_script, tmp_path):
    # Valid input that would be allowed if a field read silently fell back.
    out = run_guard(hook, "{}", tmp_path, jq_script)
    assert out.returncode == 2, out
    assert out.stderr.strip()


@pytest.mark.parametrize("hook,_payload", GUARD_DENIALS)
@pytest.mark.parametrize("raw_input", ["{not json", "[]", "", "[] {}"])
def test_guard_jq_invalid_payload_blocks(hook, _payload, raw_input, tmp_path):
    out = run_guard(hook, raw_input, tmp_path)
    assert out.returncode == 2, out
    assert out.stderr.strip()


@pytest.mark.parametrize("hook,payload", GUARD_DENIALS + [
    ("edit-surface-guard.sh", {"tool_input": {"file_path": "/opt/proj/x/scripts/a.sh"}}),
    ("edit-surface-guard.sh", {"tool_input": {"file_path": "/tmp/premortem-cleared-probe.sh"},
                               "session_id": "incident-test"}),
], ids=["grep", "edit-surface", "edit-missing-session", "edit-token-path"])
def test_guard_jq_deny_emission_failure_blocks(hook, payload, tmp_path):
    jq_script = 'if [ "$1" = "-n" ]; then exit 1; fi'
    out = run_guard(hook, json.dumps(payload), tmp_path, jq_script)
    if out.returncode != 2:
        assert out.stdout.strip(), out
        decision = json.loads(out.stdout)["hookSpecificOutput"]
        assert decision["hookEventName"] == "PreToolUse"
        assert decision["permissionDecision"] == "deny"


@pytest.mark.parametrize("hook,tool_input", [
    ("grep-guard.sh", {"command": "ls"}),
    ("edit-surface-guard.sh", {"file_path": "/tmp/jq-guard-scratch.sh"}),
])
def test_guard_jq_normal_call_allows(hook, tool_input, tmp_path):
    payload = {"tool_input": tool_input, "cwd": str(REPO), "session_id": "incident-test"}
    out = run_guard(hook, json.dumps(payload), tmp_path)
    assert out.returncode == 0, out
    assert not out.stdout.strip()


# 3. Same HANDOFF section, "two bugs found by the fix": `printf "$tab" | grep -q label` under `set -o pipefail`.
#    grep -q exits at the first hit, printf (still writing schtasks' ~75 KB) takes SIGPIPE, and pipefail turns a
#    found job into "missing". Every registered job read as missing on Windows.
CRON_LABELS = ["uncle-j-auto-maintain", "uncle-j-healthcheck-notify", "uncle-j-jcodemunch-reindex",
               "uncle-j-jdocmunch-reindex", "uncle-j-memweave-sync", "uncle-j-session-stats", "uncle-j-dreaming",
               "features/session-stats/stats.sh", "features/dreaming/dream.sh", "scripts/auto-maintain.sh",
               "scripts/healthcheck-notify.sh", "scripts/jcodemunch-reindex.sh", "scripts/jdocmunch-reindex.sh",
               "scripts/memweave/sync_memory.sh"]


def run_cron_check(health_text, tmp_path):
    fake = tmp_path / "fakebin"
    fake.mkdir(exist_ok=True)
    table = tmp_path / "tab.txt"
    # every job near the top, then far more than a pipe buffer (64 KB) of other jobs
    table.write_text("".join(f"0 1 * * * {lab} # {lab}\n" for lab in CRON_LABELS)
                     + "".join(f"0 2 * * * /usr/bin/other-job-{i} --flag\n" for i in range(6000)))
    (fake / "crontab").write_text(f"#!/bin/sh\ncat {table}\n")
    (fake / "crontab").chmod(0o755)
    stubs = "".join(f'{h}() {{ echo "{h.upper()}: $*"; }}\n' for h in ("step", "ok", "bad", "warn", "hint", "na",
                                                                        "record_fail"))
    sched = _bash_function(health_text, "scheduled_jobs") if "scheduled_jobs()" in health_text else ""
    script = ("set -o pipefail\n" + stubs + "feature_disabled() { return 1; }\nPLATFORM=linux\nREPO_ROOT=/r\n"
              + sched + _bash_function(health_text, "check_crons") + "check_crons\n")
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"})
    return out.stdout


def test_job_check_finds_jobs_in_a_large_schedule_under_pipefail(tmp_path):
    out = run_cron_check((REPO / "healthcheck.sh").read_text(encoding="utf-8"), tmp_path)
    assert "BAD" not in out and "RECORD_FAIL" not in out, out[-600:]
    assert out.count("OK: ") >= 5


# 4. HANDOFF "NEXT SESSION — start here (updated 2026-11-01, fourth session end)": ralph-wiggum was renamed
#    ralph-loop; `claude plugin install` failed under `set -e` and aborted the post-merge installer before its own
#    warning could say why. A plugin install must never be able to stop the installer.
INSTALL_CALL = re.compile(r"(^\s*|[;&|]\s*|\bthen\s+)claude\s+plugin\s+install\b")  # a call, not a message


def unguarded_plugin_installs(text):
    bad = []
    for n, line in enumerate(text.splitlines(), 1):
        code = line.split("#", 1)[0]
        if INSTALL_CALL.search(code) and not re.search(r"\|\|\s*(true|:)\b", code):
            bad.append((n, line.strip()))
    return bad


def test_a_failed_plugin_install_cannot_abort_the_installer():
    text = (REPO / "install-reliability.sh").read_text(encoding="utf-8")
    assert any(INSTALL_CALL.search(ln) for ln in text.splitlines()), "no plugin install left: update this test"
    assert unguarded_plugin_installs(text) == []


def test_the_installer_survives_a_failing_plugin_install(tmp_path):
    # Behaviour, not just the text: the install lines run under `set -e` against a `claude` that always fails.
    text = (REPO / "install-reliability.sh").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines() if INSTALL_CALL.search(ln.split("#", 1)[0])]
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "claude").write_text("#!/bin/sh\nexit 1\n")
    (fake / "claude").chmod(0o755)
    script = "set -e\n" + "\n".join(lines) + "\necho REACHED_END\n"
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                         env={**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"})
    assert "REACHED_END" in out.stdout


# 5. Same platform HANDOFF section: MSYS rewrote `schtasks /query` into `C:/util/apps/Git/query`, so schtasks
#    failed with a usage error and every job read as missing. Every schtasks call must suppress the conversion.
def schtasks_calls_without_msys_guard(paths):
    bad = []
    for path in paths:
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            code = line.split("#", 1)[0]
            if re.search(r"(^|[;&|(]\s*|\s)schtasks(\.exe)?\s+/", code) and "MSYS2_ARG_CONV_EXCL" not in code:
                bad.append(f"{path.relative_to(REPO)}:{n}")
    return bad


def _shell_files():
    out = subprocess.run(["git", "ls-files", "*.sh"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [REPO / p for p in out.split() if (REPO / p).is_file()]


def test_every_schtasks_call_suppresses_msys_path_conversion():
    files = _shell_files()
    assert any("schtasks" in f.read_text(encoding="utf-8", errors="ignore") for f in files)
    assert schtasks_calls_without_msys_guard(files) == []
