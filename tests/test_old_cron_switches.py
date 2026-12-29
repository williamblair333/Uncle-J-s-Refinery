"""Kill-switch tests for the older uncle-j-* cron scripts."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

CASES = [
    ("scripts/jcodemunch-reindex.sh", [], "QF_JCODEMUNCH_REINDEX_ROOT", "uncle-j-jcodemunch-reindex"),
    ("scripts/venv_sync.py", [], "QF_VENV_SYNC_ROOT", "uncle-j-venv-sync"),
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
    ("scripts/wheelhouse.sh", ["cron"], "REFINERY_ROOT", "uncle-j-wheelhouse"),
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


def test_wheelhouse_cron_runs_when_only_another_job_is_off(tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state/disabled-features").write_text("uncle-j-gpu-watch\n", encoding="utf-8")
    res = _run_script("scripts/wheelhouse.sh", ["cron"], "REFINERY_ROOT", tmp_path)
    assert res.returncode == 1 and "FAIL .venv: no venv at" in res.stdout, res


@pytest.mark.parametrize("off,args,rc,said", [
    ("uncle-j-focus-check", [], 0, "switched off by state/disabled-features (uncle-j-focus-check)"),
    ("uncle-j-gpu-watch", [], 1, "session-stats failed"),
    (None, [], 1, "session-stats failed"),
    ("uncle-j-focus-check", ["--dry-run"], 1, "session-stats failed"),
])
def test_focus_check_switch(tmp_path: Path, off: str | None, args: list[str], rc: int, said: str) -> None:
    # A copy with a stats script that fails, so a run that isn't switched off stops before Telegram.
    script = tmp_path / "features/focus-check/focus-check.sh"
    stats = tmp_path / "features/session-stats/stats.sh"
    for path in (script, stats):
        path.parent.mkdir(parents=True)
    script.write_text((REPO_ROOT / "features/focus-check/focus-check.sh").read_text(encoding="utf-8"), encoding="utf-8")
    stats.write_text("exit 1\n", encoding="utf-8")
    (tmp_path / "state").mkdir()
    if off:
        (tmp_path / "state/disabled-features").write_text(f"{off}\n", encoding="utf-8")
    res = subprocess.run(["bash", str(script), *args], capture_output=True, text=True, timeout=15)
    assert res.returncode == rc and said in res.stdout + res.stderr, res


@pytest.mark.parametrize("off,args,runs", [
    ("uncle-j-cron-catchup", [], False),
    ("uncle-j-cron-catchup", ["--dry-run"], True),
    ("uncle-j-gpu-watch", [], True),
])
def test_cron_catchup_switch(tmp_path: Path, monkeypatch, capsys, off: str, args: list[str], runs: bool) -> None:
    # In process, and stopped at its first step: a real run could start the real missed jobs.
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    import cron_catchup

    class Reached(Exception):
        pass

    def first_step():
        raise Reached

    (tmp_path / "state").mkdir()
    (tmp_path / "state/disabled-features").write_text(f"{off}\n", encoding="utf-8")
    monkeypatch.setattr(cron_catchup, "ROOT", tmp_path)
    monkeypatch.setattr(cron_catchup, "downtime_gap", first_step)
    if runs:
        with pytest.raises(Reached):
            cron_catchup.main(args)
    else:
        assert cron_catchup.main(args) == 0
        assert capsys.readouterr().out == "switched off by state/disabled-features (uncle-j-cron-catchup)\n"


def _old_code_stamp(root: Path) -> None:
    (root / "state/jcodemunch-last-indexed.sha").write_text("0" * 40, encoding="utf-8")


def _old_memory_index(root: Path) -> None:
    index = root / ".uncle-j-memory/.memweave/index.sqlite"
    index.parent.mkdir(parents=True)
    index.touch()
    os.utime(index, (0, 0))


def _docs_index(root: Path, sections: list[str]) -> None:
    """An index of a repo with one commit, recorded at another commit."""
    docs = root / "docs-repo"
    for args in (["init", "-q", str(docs)], ["-C", str(docs), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                              "commit", "-q", "--allow-empty", "--no-verify", "-m", "one"]):
        subprocess.run(["git", *args], check=True, capture_output=True, timeout=15)
    index = root / ".doc-index/local"
    index.mkdir(parents=True)
    (index / "Uncle-J-s-Refinery.json").write_text(
        json.dumps({"sections": sections, "source_root": str(docs), "head_sha": "0" * 40}), encoding="utf-8")
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/python").symlink_to(sys.executable)


def _old_docs_index(root: Path) -> None:
    _docs_index(root, ["one"])


def _broken_docs_index(root: Path) -> None:
    _docs_index(root, [])


def _nothing(root: Path) -> None:
    pass


HEALTH = [
    ("check_wheelhouse", "uncle-j-wheelhouse", _nothing, "WARN no offline copy"),
    ("check_jcodemunch_index_fresh", "uncle-j-jcodemunch-reindex", _old_code_stamp, "BAD jcodemunch index is"),
    ("check_memweave_fresh", "uncle-j-memweave-sync", _old_memory_index, "BAD memweave index stale"),
    ("check_docmunch_indexed", "uncle-j-jdocmunch-reindex", _old_docs_index, "BAD jdocmunch Refinery index STALE"),
    ("check_repo_scout", "uncle-j-repo-scout", _nothing, "WARN repo scout cron installed but no finished run"),
]


def _health(root: Path, check: str, off: str, setup) -> str:
    text = (REPO_ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    functions = "".join(text[text.index(f"\n{name}() {{"):].split("\n}\n", 1)[0] + "\n}\n"
                        for name in ("feature_disabled", "docs_index_command", check))
    (root / "state").mkdir()
    (root / "state/disabled-features").write_text(f"{off}\n", encoding="utf-8")
    setup(root)
    stubs = ('step() { :; }; hint() { :; }; record_fail() { :; }; not_here() { return 1; }; ok() { echo "OK $*"; }; '
             'na() { echo "NA $*"; }; warn() { echo "WARN $*"; }; bad() { echo "BAD $*"; }; '
             'scheduled_jobs() { echo uncle-j-repo-scout; }\n')
    env = {**os.environ, "REPO_ROOT": str(root), "HOME": str(root)}
    env.pop("WORKER_STACK", None)
    res = subprocess.run(["bash", "-uc", stubs + functions + check], capture_output=True, text=True, env=env, timeout=30)
    assert not res.stderr, res
    return res.stdout


@pytest.mark.parametrize("check,tag,setup,complaint", HEALTH, ids=[h[1] for h in HEALTH])
def test_health_does_not_complain_about_a_job_switched_off(tmp_path: Path, check: str, tag: str, setup, complaint: str) -> None:
    out = _health(tmp_path, check, tag, setup)
    assert out.startswith("NA ") and "disabled on this host" in out and out.count("\n") == 1, out


@pytest.mark.parametrize("check,tag,setup,complaint", HEALTH, ids=[h[1] for h in HEALTH])
def test_health_still_complains_when_another_job_is_off(tmp_path: Path, check: str, tag: str, setup, complaint: str) -> None:
    assert _health(tmp_path, check, "uncle-j-gpu-watch", setup).startswith(complaint)


@pytest.mark.parametrize("check,tag,setup,complaint", [
    ("check_memweave_fresh", "uncle-j-memweave-sync", _nothing, "BAD memweave index missing"),
    ("check_docmunch_indexed", "uncle-j-jdocmunch-reindex", _broken_docs_index, "BAD jdocmunch Refinery index BROKEN"),
], ids=["memory-missing", "docs-broken"])
def test_the_switch_hides_only_an_old_index(tmp_path: Path, check: str, tag: str, setup, complaint: str) -> None:
    assert _health(tmp_path, check, tag, setup).startswith(complaint)
