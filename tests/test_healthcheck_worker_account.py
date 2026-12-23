"""healthcheck.sh on a worker account: what is missing there is skipped, what is broken still fails."""
import json
import os
import shutil
import subprocess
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
