"""Kill-switch tests for the older uncle-j-* cron scripts."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

CASES = [
    ("scripts/jcodemunch-reindex.sh", [], "QF_JCODEMUNCH_REINDEX_ROOT", "uncle-j-jcodemunch-reindex"),
    ("scripts/auto-maintain.sh", [], "QF_AUTO_MAINTAIN_ROOT", "uncle-j-auto-maintain"),
    ("scripts/jdocmunch-reindex.sh", [], "QF_JDOCMUNCH_REINDEX_ROOT", "uncle-j-jdocmunch-reindex"),
    ("scripts/healthcheck-notify.sh", [], "QF_HEALTHCHECK_NOTIFY_ROOT", "uncle-j-healthcheck-notify"),
    ("scripts/agy-scratch-clean.py", [], "QF_AGY_SCRATCH_CLEAN_ROOT", "uncle-j-agy-scratch-clean"),
    ("scripts/gpu_watch.py", ["--cron"], "QF_GPU_WATCH_ROOT", "uncle-j-gpu-watch"),
    ("scripts/memweave/sync_memory.sh", ["--all"], "QF_MEMWEAVE_SYNC_ROOT", "uncle-j-memweave-sync"),
    ("scripts/scout/run.py", ["run"], "QF_REPO_SCOUT_ROOT", "uncle-j-repo-scout"),
    ("features/session-stats/stats.sh", ["--cron"], "QF_SESSION_STATS_ROOT", "uncle-j-session-stats"),
    ("scripts/stack-alerts-send.sh", [], "QF_STACK_ALERTS_SEND_ROOT", "uncle-j-stack-alerts-send"),
    ("scripts/stack-alerts-poll.sh", [], "QF_STACK_ALERTS_POLL_ROOT", "uncle-j-stack-alerts-poll"),
    ("scripts/telegram-gateway-poll.sh", [], "QF_TELEGRAM_GATEWAY_POLL_ROOT", "uncle-j-telegram-gateway"),
]


def _run_script(script: str, args: list[str], env_var: str, root: Path) -> subprocess.CompletedProcess[str]:
    path = REPO_ROOT / script
    runner = sys.executable if script.endswith(".py") else "bash"
    env = {**os.environ, env_var: str(root)}
    return subprocess.run([runner, str(path), *args], capture_output=True, text=True, env=env, timeout=15)


@pytest.mark.parametrize("script,args,env_var,tag", CASES, ids=[c[3] for c in CASES])
def test_disabled_feature_switches_off_cron(tmp_path: Path, script: str, args: list[str], env_var: str, tag: str) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "disabled-features").write_text(f"{tag}\n", encoding="utf-8")

    res = _run_script(script, args, env_var, tmp_path)
    assert res.returncode == 0, f"{script} failed: stdout={res.stdout!r} stderr={res.stderr!r}"
    assert res.stdout.strip() == f"switched off by state/disabled-features ({tag})"


@pytest.mark.parametrize(
    "script,args,env_var,tag",
    [
        ("scripts/agy-scratch-clean.py", ["--help"], "QF_AGY_SCRATCH_CLEAN_ROOT", "uncle-j-agy-scratch-clean"),
        ("scripts/gpu_watch.py", ["--help"], "QF_GPU_WATCH_ROOT", "uncle-j-gpu-watch"),
        ("scripts/scout/run.py", ["--help"], "QF_REPO_SCOUT_ROOT", "uncle-j-repo-scout"),
        ("features/session-stats/stats.sh", ["--cron", "--dry-run"], "QF_SESSION_STATS_ROOT", "uncle-j-session-stats"),
    ],
    ids=["agy-scratch-help", "gpu-watch-help", "repo-scout-help", "session-stats-dry-run"],
)
def test_non_run_modes_ignore_kill_switch(tmp_path: Path, script: str, args: list[str], env_var: str, tag: str) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "disabled-features").write_text(f"{tag}\n", encoding="utf-8")

    res = _run_script(script, args, env_var, tmp_path)
    assert res.returncode == 0, f"{script} {args} failed: {res.stderr!r}"
    assert f"switched off by state/disabled-features ({tag})" not in res.stdout
