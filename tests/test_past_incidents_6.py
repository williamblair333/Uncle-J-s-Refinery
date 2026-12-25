"""Regression tests for past incidents, round 6. Each was seen to fail with its fix undone (2026-12-25)."""
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _stub(bin_dir, name, body):
    bin_dir.mkdir(parents=True, exist_ok=True)
    path = bin_dir / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _bash_function(text, name):
    return re.search(rf"^{name}\(\) {{\n.*?^}}\n", text, re.S | re.M).group(0)


def _git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main", *args],
        cwd=cwd, check=True, capture_output=True, text=True,
    )


def _run_grep_guard(command, cwd, tmp_path, env_extra=None):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "UJ_HOOK_LOG": str(tmp_path / "hook-blocks.log"),
    }
    if env_extra:
        env.update(env_extra)
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd), "session_id": "incident-6"}
    return subprocess.run(
        ["bash", str(REPO / "hooks/discipline/grep-guard.sh")],
        input=json.dumps(payload), capture_output=True, text=True, cwd=REPO, timeout=15, env=env,
    )


# HANDOFF: "2026-12-02 — tc-vmh-02 install, agy model names, jail logins"
# Cause: agy-jail mounts a fresh tmpfs on /run, leaving /etc/resolv.conf dangling when it symlinks into /run.
def test_agy_jail_binds_resolv_conf_target_in_run(tmp_path):
    home = tmp_path / "home"
    (home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (home / ".gemini" / "antigravity-cli" / "settings.json").write_text("{}", encoding="utf-8")
    job = tmp_path / "job"
    job.mkdir()
    fake_run = tmp_path / "fake-run"
    (fake_run / "systemd" / "resolve").mkdir(parents=True)
    target = fake_run / "systemd" / "resolve" / "stub-resolv.conf"
    target.write_text("nameserver 127.0.0.53\n", encoding="utf-8")
    fake_resolv = tmp_path / "resolv.conf"
    fake_resolv.symlink_to(target)

    fake_bin = tmp_path / "bin"
    bwrap_args = tmp_path / "bwrap-args.txt"
    _stub(fake_bin, "bwrap", 'printf "%s\\n" "$@" > "$BWRAP_ARGS"\n')

    script = (REPO / "features/antigravity/agy-jail").read_text(encoding="utf-8")
    patched = (
        script
        .replace("PATH=/usr/bin:/bin", f"PATH={fake_bin}:/usr/bin:/bin")
        .replace('R="$(cd "$HERE/../.." && pwd -P)"', f'R="{REPO}"')
        .replace("/etc/resolv.conf", str(fake_resolv))
        .replace("/run/*", f"{fake_run}/*")
    )
    jail_copy = tmp_path / "agy-jail"
    jail_copy.write_text(patched, encoding="utf-8")
    jail_copy.chmod(0o755)

    env = {
        "HOME": str(home),
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
        "BWRAP_ARGS": str(bwrap_args),
        "DELEGATE_LOCAL_ONLY": "",
        "AGY_JAIL_EXTRA": "",
    }
    res = subprocess.run(["bash", str(jail_copy), str(job), "true"], capture_output=True, text=True, env=env, timeout=15)
    assert res.returncode == 0, res.stderr
    args = bwrap_args.read_text(encoding="utf-8").splitlines()
    pairs = list(zip(args, args[1:], args[2:]))
    assert ("--ro-bind", str(target), str(target)) in pairs, args


# HANDOFF: "2026-11-30 — stray files landed"
# Cause: deployed global-skills symlinks pointed at untracked skill dirs, failing healthcheck's untracked-skills gate.
def test_healthcheck_flags_untracked_deployed_skill(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "init")

    skill = repo / "global-skills" / "untracked-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: untracked-skill\ndescription: test\n---\n", encoding="utf-8")
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    (home / ".claude" / "skills" / "untracked-skill").symlink_to(skill)

    health_text = (REPO / "healthcheck.sh").read_text(encoding="utf-8")
    stubs = "".join(f'{h}() {{ echo "{h.upper()}: $*"; }}\n' for h in ("step", "ok", "bad", "hint", "record_fail"))
    script = f'REPO_ROOT="{repo}"\n{stubs}{_bash_function(health_text, "check_untracked_skills")}check_untracked_skills\n'
    res = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, timeout=15,
        env={**os.environ, "HOME": str(home)},
    )
    assert res.returncode == 0, res.stderr
    assert "BAD: 1 untracked global-skills entry(ies) not yet committed" in res.stdout
    assert "RECORD_FAIL: untracked-skills" in res.stdout


# HANDOFF: "2026-11-30 (b6, late) — local AI documented for a human rebuild"
# Cause: grep-guard treated $(find ...) against an external model directory as an unresolved source read.
def test_grep_guard_allows_head_and_find_on_external_models(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    models = tmp_path / "models" / "gguf"
    models.mkdir(parents=True)
    (models / "qwen.gguf").write_bytes(b"GGUF\x00" * 16)

    for cmd in (
        f'head -c 16 $(find {models} -type f -name "*.gguf")',
        f'for f in $(find {models} -type f -name "*.gguf"); do head -c 16 "$f"; done',
    ):
        res = _run_grep_guard(cmd, repo, tmp_path, {"UNCLE_J_PROJ_ROOT": str(tmp_path)})
        assert res.returncode == 0, (cmd, res.stderr)
        assert not res.stdout.strip(), (cmd, res.stdout)


def _doc_gate(repo):
    return subprocess.run(["bash", str(REPO / "scripts/session-end-check.sh")],
                          cwd=repo, capture_output=True, text=True, timeout=15)


# HANDOFF: "2026-10-26 (main host) — scout state no longer trips the doc gate"
# Cause: scout/ was not excluded from .session-end.yml, so committing scout/*.json required CHANGELOG/HANDOFF.
def test_scout_state_only_commit_does_not_trip_doc_gate(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "README.md").write_text("init\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "init")

    (repo / ".session-end.yml").write_text((REPO / ".session-end.yml").read_text(encoding="utf-8"), encoding="utf-8")
    (repo / "scout").mkdir()
    (repo / "scout" / "answers.json").write_text("{}\n", encoding="utf-8")
    _git(repo, "add", "scout/answers.json")

    # A wrapper, not a symlink: through a symlink Python no longer finds its own venv's packages.
    _stub(repo / ".venv" / "bin", "python3", f'exec "{sys.executable}" "$@"\n')

    # The gate must be working here, or the scout check below would pass for the wrong reason.
    (repo / "tool.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "tool.py")
    blocked = _doc_gate(repo)
    assert blocked.returncode != 0 and "CHANGELOG" in blocked.stdout + blocked.stderr, (blocked.stdout, blocked.stderr)
    _git(repo, "reset", "-q", "tool.py")

    res = _doc_gate(repo)
    assert res.returncode == 0, (res.stdout, res.stderr)


# HANDOFF: "2026-10-23 (main host) — dcup vendored + guard hook; stale claims released"
# Cause: dcup scan missed compose.yaml and scanned parked/old directories, retaining stale port claims.
def test_dcup_scan_handles_compose_yaml_and_skips_parked_dirs(tmp_path):
    reg = tmp_path / "registry"
    reg.mkdir()
    (reg / "registry.lock").write_text("", encoding="utf-8")

    scan_dir = tmp_path / "proj"
    (scan_dir / "active_yml").mkdir(parents=True)
    (scan_dir / "active_yml" / "compose.yml").write_text("services:\n  web:\n    ports: ['8001:80']\n", encoding="utf-8")
    (scan_dir / "active_yaml").mkdir(parents=True)
    (scan_dir / "active_yaml" / "compose.yaml").write_text("services:\n  api:\n    ports: ['8002:80']\n", encoding="utf-8")
    (scan_dir / "old" / "parked").mkdir(parents=True)
    (scan_dir / "old" / "parked" / "compose.yml").write_text("services:\n  dead:\n    ports: ['8003:80']\n", encoding="utf-8")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    # The CI image has no sqlite3 command, so Python stands in for it: rows print as a|b.
    stand_in = fake_bin / "sqlite3"
    stand_in.write_text(
        f"#!{sys.executable}\n"
        "import sqlite3, sys\n"
        "conn = sqlite3.connect(sys.argv[-2], isolation_level=None)\n"
        "part = ''\n"
        "for piece in sys.argv[-1].split(';'):\n"
        "    part += piece + ';'\n"
        "    if sqlite3.complete_statement(part):\n"
        "        for row in conn.execute(part):\n"
        "            print('|'.join('' if v is None else str(v) for v in row))\n"
        "        part = ''\n",
        encoding="utf-8",
    )
    stand_in.chmod(0o755)
    docker_stub = _stub(
        fake_bin, "docker",
        'if [ "$1" = "compose" ] && [ "$2" = "version" ]; then echo "2.29.0"; exit 0; fi\n'
        'if [ "$1" = "compose" ] && [ "$2" = "-f" ]; then\n'
        '  case "$3" in\n'
        '    *active_yml*) echo \'{"services":{"web":{"ports":[{"published":"8001","protocol":"tcp","host_ip":"0.0.0.0"}]}}}\';;\n'
        '    *active_yaml*) echo \'{"services":{"api":{"ports":[{"published":"8002","protocol":"tcp","host_ip":"0.0.0.0"}]}}}\';;\n'
        '    *parked*) echo \'{"services":{"dead":{"ports":[{"published":"8003","protocol":"tcp","host_ip":"0.0.0.0"}]}}}\';;\n'
        '  esac\n'
        '  exit 0\n'
        'fi\n'
        'exit 1\n',
    )
    env = {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "DCUP_REGISTRY_DIR": str(reg),
        "DOCKER_BIN": str(docker_stub),
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
    }
    res = subprocess.run(
        ["bash", str(REPO / "features/dcup/dcup"), "scan", str(scan_dir)],
        capture_output=True, text=True, timeout=15, env=env,
    )
    assert res.returncode == 0, (res.stdout, res.stderr)
    with sqlite3.connect(reg / "ports.db") as conn:
        rows = sorted(conn.execute("SELECT project, host_port FROM port_claims").fetchall())
    assert rows == [("active_yaml", 8002), ("active_yml", 8001)], rows


# HANDOFF: "2026-07-30 (session 2) — fix(platform): close the port's silent-failure gaps"
# Cause: grep-guard hardcoded /opt/proj, so /c/opt/proj paths on Windows looked external and were allowed.
def test_grep_guard_recognizes_msys_repo_root(tmp_path):
    res = _run_grep_guard("cat /c/opt/proj/some-repo/src/app.py", tmp_path, tmp_path)
    assert res.returncode == 0, res.stderr
    decision = json.loads(res.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny", decision
