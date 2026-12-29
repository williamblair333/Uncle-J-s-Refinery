"""healthcheck.sh on a worker account: what is missing there is skipped, what is broken still fails."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ("check_jcodemunch_path check_mcp_timeout check_crons check_auto_maintain_cron check_post_merge_hook "
          "check_docmunch_indexed check_jcodemunch_index_fresh check_embedding_canary check_memweave_fresh")
MAINTAIN = "5 3 * * * true # uncle-j-auto-maintain"


def script(path, body, mode=0o755):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(mode)


@pytest.fixture
def account(tmp_path):
    """A session checkout and a separate stack checkout, with fake `claude` and `crontab` commands."""
    repo, stack, home = tmp_path / "session", tmp_path / "stack", tmp_path / "home"
    definitions = (ROOT / "healthcheck.sh").read_text(encoding="utf-8").split("# ===== main ===")[0]
    script(repo / "healthcheck.sh", definitions + f'\nfor c in {CHECKS}; do $c; done\necho "failed=$checks_failed $first_fail"\n')
    (repo / "lib").mkdir()
    shutil.copy(ROOT / "lib/nvidia.sh", repo / "lib")
    script(stack / "healthcheck.sh", "")
    for checkout in (repo, stack):
        script(checkout / ".venv/bin/jcodemunch-mcp", "")
    script(home / ".claude/settings.json", json.dumps({"env": {}}), 0o644)

    def run(registered=stack, crontab=""):
        script(tmp_path / "bin/claude", f"#!/bin/sh\necho '  Command: {registered}/.venv/bin/jcodemunch-mcp'\n")
        script(tmp_path / "bin/crontab", f"#!/bin/sh\necho '{crontab}'\n")
        r = subprocess.run(["bash", str(repo / "healthcheck.sh")], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL, start_new_session=True,
                           env={"HOME": str(home), "PATH": f"{tmp_path}/bin:{os.environ['PATH']}"})
        return r.stdout.strip(), r.stderr
    run.repo, run.stack, run.home = repo, stack, home
    return run


def test_missing_things_are_skipped_by_name(account):
    last, log = account()
    assert last == "failed=0", log
    for what in ("MCP_TIMEOUT", "uncle-j-memweave-sync", "post-merge hook", "jdocmunch index",
                 "reindex stamp", "embedding model", "memweave index"):
        assert any(what in line and "worker account" in line for line in log.splitlines()), what


def test_broken_mcp_path_fails(account):
    (account.stack / ".venv/bin/jcodemunch-mcp").unlink()
    assert account()[0] == "failed=1 jcodemunch-path-broken"


def test_path_outside_any_stack_checkout_fails(account):
    (account.stack / "healthcheck.sh").unlink()
    last, log = account()
    assert last.endswith("jcodemunch-wrong-scope") and "worker account" not in log


def test_stale_or_wrong_values_still_fail(account):
    index = account.home / ".uncle-j-memory/.memweave/index.sqlite"
    script(index, "")
    os.utime(index, (time.time() - 72 * 3600,) * 2)
    (account.home / ".claude/settings.json").write_text(json.dumps({"env": {"MCP_TIMEOUT": "5"}}))
    assert account()[0] == "failed=2 mcp-timeout"


def test_account_with_the_stack_jobs_is_never_a_worker(account):
    last, log = account(crontab=MAINTAIN)
    assert last.endswith("jcodemunch-wrong-scope") and "worker account" not in log


def test_main_checkout_that_lost_its_crontab_still_fails(account):
    last, log = account(registered=account.repo)
    assert last != "failed=0" and "job missing: uncle-j-auto-maintain" in log and "worker account" not in log


def docs_index(account, **manifest):
    """A docs index folder, with a Refinery index in it when `manifest` is given."""
    index = account.home / ".doc-index/local"
    index.mkdir(parents=True)
    for checkout in (account.repo, account.stack):
        script(checkout / ".venv/bin/python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    script(account.repo / "config/docs-index-ignore.txt", "# comment\n\nbench/probes-*.json\n", 0o644)
    if manifest:
        script(index / "Uncle-J-s-Refinery.json", json.dumps({"source_root": str(account.repo), **manifest}), 0o644)


def stale_docs_index(account):
    git = ["git", "-C", str(account.repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "a"], ["commit", "-q", "--allow-empty", "-m", "b"]):
        subprocess.run([*git, *args], check=True)
    old = subprocess.run([*git, "rev-parse", "HEAD~1"], check=True, capture_output=True, text=True).stdout.strip()
    docs_index(account, sections=[{}], head_sha=old)


def index_command(account, stack):
    return (f"fix: {stack}/.venv/bin/jdocmunch-mcp index-local --path {account.repo} --name Uncle-J-s-Refinery "
            "--no-ai-summaries --extra-ignore-pattern bench/probes-\\*.json\n")


def test_docs_index_folder_with_no_index_is_skipped_on_a_worker_account(account):
    docs_index(account)  # a stray lock file had made the folder (2026-12-29)
    (account.home / ".doc-index/local/probe.json.lock").touch()
    last, log = account()
    assert last == "failed=0" and "jdocmunch index: not set up on this worker account" in log, log


def test_docs_index_folder_with_no_index_fails_on_the_main_account(account):
    docs_index(account)
    log = account(registered=account.repo)[1]
    assert "X   jdocmunch index has no repo manifests" in log
    assert index_command(account, account.repo) in log, log


def test_stale_docs_index_warns_on_a_worker_account(account):
    stale_docs_index(account)
    last, log = account()
    assert last == "failed=0" and "W   jdocmunch Refinery index is stale — 1 commit(s) behind" in log, log
    assert index_command(account, account.stack) in log, log


def test_stale_docs_index_fails_on_the_main_account(account):
    stale_docs_index(account)
    log = account(registered=account.repo)[1]
    assert "X   jdocmunch Refinery index STALE" in log and "jdocmunch-reindex.sh" in log, log


def test_broken_docs_index_still_fails_on_a_worker_account(account):
    docs_index(account, sections=[])
    last, log = account()
    assert last == "failed=1 jdocmunch-index-stale"
    assert index_command(account, account.stack).rstrip("\n") + " --rebuild\n" in log, log


@pytest.mark.parametrize("content", ['{"source_root": "/x', "null", '{"sections": 1}'])
@pytest.mark.parametrize("worker", [True, False])
def test_unreadable_docs_index_is_moved_away_first(account, worker, content):
    # index-local fails on a file cut short, even with --rebuild (2026-12-29)
    docs_index(account, sections=[{}])
    file = account.home / ".doc-index/local/Uncle-J-s-Refinery.json"
    file.write_text(content)
    stack = account.stack if worker else account.repo
    last, log = account(registered=stack)
    assert last != "failed=0"
    command = index_command(account, stack).removeprefix("fix: ")
    assert f"fix: mv {file}{{,.broken}} && {command}" in log, log


def test_only_other_repos_indexed_is_skipped_on_a_worker_and_fails_on_the_main_account(account):
    docs_index(account, sections=[{}])
    index = account.home / ".doc-index/local"
    (index / "Uncle-J-s-Refinery.json").rename(index / "other.json")
    last, log = account()
    assert last == "failed=0" and "index for Uncle-J-s-Refinery: not set up on this worker account" in log, log
    assert "X   jdocmunch has no index for Uncle-J-s-Refinery" in account(registered=account.repo)[1]
