"""The Gitea CI workflow's shell checks must be able to fail (2026-12-03, quality framework
Stage 1 item 5). `find -exec bash -n {} \\;` exits 0 whatever bash -n says, and the
auxiliary-installer loop printed FAIL but exited 0. These tests run the workflow's own
`run:` scripts, under the shell the workflow declares, against a throwaway tree."""

import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = REPO / ".gitea" / "workflows" / "ci.yml"
AUX = ("install-reliability.sh", "install-guardrails.sh", "install-langfuse.sh")
BAD = "if then\n"
GOOD = "#!/usr/bin/env bash\necho ok\n"


def _workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def _step(name):
    for job in _workflow()["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == name:
                return step
    raise AssertionError(f"no step named {name!r} in {WORKFLOW}")


def _run(step, cwd):
    # GitHub/Gitea `shell: bash` runs `bash --noprofile --norc -eo pipefail {0}`.
    shell = step.get("shell") or (_workflow().get("defaults") or {}).get("run", {}).get("shell")
    assert shell == "bash", "the workflow must declare shell: bash (it adds -e -o pipefail)"
    return subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
                          cwd=cwd, capture_output=True, text=True)


def test_every_run_step_gets_pipefail():
    # Without an explicit shell, a step runs `bash -e {0}`: `curl ... | sh` passes when curl fails.
    assert (_workflow().get("defaults") or {}).get("run", {}).get("shell") == "bash"


@pytest.mark.parametrize("where", ["top.sh", "deep/nested/x.sh"])
def test_syntax_step_fails_on_a_syntax_error(tmp_path, where):
    (tmp_path / "ok.sh").write_text(GOOD)
    bad = tmp_path / where
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text(BAD)
    r = _run(_step("bash -n (syntax check)"), tmp_path)
    assert r.returncode != 0, r.stdout + r.stderr


def test_syntax_step_passes_on_clean_tree(tmp_path):
    (tmp_path / "a.sh").write_text(GOOD)
    (tmp_path / "b.sh").write_text(GOOD)
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "vendored.sh").write_text(BAD)  # excluded, as before
    r = _run(_step("bash -n (syntax check)"), tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr


def test_syntax_step_passes_on_this_repo():
    r = _run(_step("bash -n (syntax check)"), REPO)
    assert r.returncode == 0, r.stdout + r.stderr


def _aux_tree(tmp_path, bad=None, missing=None):
    for f in AUX:
        if f != missing:
            (tmp_path / f).write_text(BAD if f == bad else GOOD)
    return tmp_path


def test_aux_step_passes_when_all_installers_parse(tmp_path):
    r = _run(_step("bash -n on auxiliary installers"), _aux_tree(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert all(f"OK  {f}" in r.stdout for f in AUX)


@pytest.mark.parametrize("bad", AUX)
def test_aux_step_fails_on_a_syntax_error(tmp_path, bad):
    r = _run(_step("bash -n on auxiliary installers"), _aux_tree(tmp_path, bad=bad))
    assert r.returncode != 0
    assert f"FAIL  {bad}" in r.stdout


def test_aux_step_fails_when_an_installer_is_missing(tmp_path):
    # The list names three files; one gone means a rename or delete CI must be told about.
    r = _run(_step("bash -n on auxiliary installers"), _aux_tree(tmp_path, missing=AUX[1]))
    assert r.returncode != 0
    assert f"MISSING  {AUX[1]}" in r.stdout
