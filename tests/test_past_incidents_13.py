"""Past incident: a short network outage at the CI runner (see bench/incident-controls.md).

HANDOFF: "2026-11-30 (b6) — START HERE: local LLM delegatable; #449, #453 still open"
Cause: archive.ubuntu.com and GitHub were unreachable for about 20 minutes. Healthy pull requests went red, and one
job hung for over 45 minutes. The steps that download now try again, and every job has a time limit. These tests run
the workflow's own scripts with a network that fails.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
JOBS = yaml.safe_load((REPO / ".gitea" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]
RUNS = [(f"{job}: {step.get('name')}", step["run"])
        for job, body in JOBS.items() for step in body["steps"] if "run" in step]
COMMANDS = [(name, line.strip()) for name, run in RUNS for line in run.splitlines()
            if not line.strip().startswith("#")]
DOWNLOADS = [pytest.param(run, id=name) for name, run in RUNS if re.search(r"\buv sync\b|/uv/install\.sh", run)]


def _run_with_failures(script, tmp_path, failures):
    """Run a step whose first `failures` downloads fail; return the result and how often it tried."""
    tries = tmp_path / "tries"
    tries.write_text("", encoding="utf-8")
    download = f"#!/bin/sh\necho x >> '{tries}'\n[ $(wc -l < '{tries}') -gt {failures} ] || exit 6\necho true\n"
    for name, text in {"curl": download, "uv": download, "sleep": "#!/bin/sh\n"}.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
        (tmp_path / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path)}
    done = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
                          cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    return done, len(tries.read_text(encoding="utf-8").splitlines())


def test_the_download_steps_were_found():
    assert len(DOWNLOADS) >= 3


@pytest.mark.parametrize("script", DOWNLOADS)
def test_step_survives_two_failed_downloads(script, tmp_path):
    done, tries = _run_with_failures(script, tmp_path, 2)
    assert (done.returncode, tries) == (0, 3), done.stdout + done.stderr


@pytest.mark.parametrize("script", DOWNLOADS)
def test_step_gives_up_and_fails_when_the_network_stays_down(script, tmp_path):
    done, tries = _run_with_failures(script, tmp_path, 1000)
    assert done.returncode != 0
    assert tries <= 5


def test_every_curl_and_apt_update_asks_for_retries():
    curls = [(name, line) for name, line in COMMANDS if re.search(r"\bcurl\s", line)]
    updates = [(name, line) for name, line in COMMANDS if re.search(r"\bapt-get\b.*\bupdate\b", line)]
    assert curls and updates
    assert not [c for c in curls if not re.search(r"--retry [1-9]", c[1]) or "--retry-all-errors" not in c[1]]
    assert not [u for u in updates if not re.search(r"Acquire::Retries=[1-9]", u[1])]


def test_every_job_has_a_time_limit():
    assert not [job for job, body in JOBS.items() if not 0 < body.get("timeout-minutes", 0) <= 60]
