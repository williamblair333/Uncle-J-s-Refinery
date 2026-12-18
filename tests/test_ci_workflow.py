"""The Gitea CI workflow's shell checks must be able to fail (2026-12-03, quality framework
Stage 1 item 5). `find -exec bash -n {} \\;` exits 0 whatever bash -n says, and the
auxiliary-installer loop printed FAIL but exited 0. These tests run the workflow's own
`run:` scripts, under the shell the workflow declares, against a throwaway tree."""

import re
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


def _commit(tree):
    # CI checks out a git clone; the syntax step lists tracked files only.
    (tree / ".gitignore").write_text(".venv/\nignored/\n")
    for cmd in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", *cmd], cwd=tree, check=True, capture_output=True)
    return tree


def test_every_run_step_gets_pipefail():
    # Without an explicit shell, a step runs `bash -e {0}`: `curl ... | sh` passes when curl fails.
    assert (_workflow().get("defaults") or {}).get("run", {}).get("shell") == "bash"


@pytest.mark.parametrize("where", ["top.sh", "deep/nested/x.sh"])
def test_syntax_step_fails_on_a_syntax_error(tmp_path, where):
    (tmp_path / "ok.sh").write_text(GOOD)
    bad = tmp_path / where
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text(BAD)
    r = _run(_step("bash -n (syntax check)"), _commit(tmp_path))
    assert r.returncode != 0, r.stdout + r.stderr


def test_syntax_step_passes_on_clean_tree(tmp_path):
    (tmp_path / "a.sh").write_text(GOOD)
    (tmp_path / "b.sh").write_text(GOOD)
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "vendored.sh").write_text(BAD)  # excluded, as before
    r = _run(_step("bash -n (syntax check)"), _commit(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr


def test_syntax_step_skips_untracked_and_ignored_scripts(tmp_path):
    # 2026-12-18: a broken script under gitignored reviewed/ failed the local pre-push run of
    # this step; CI's fresh clone never has it. Check what git tracks, not what is on disk.
    (tmp_path / "a.sh").write_text(GOOD)
    (tmp_path / "ignored").mkdir()
    (tmp_path / "ignored" / "theirs.sh").write_text(BAD)
    _commit(tmp_path)
    (tmp_path / "scratch.sh").write_text(BAD)  # untracked, never pushed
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


def _non_comment_lines(script: str) -> str:
    return "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))


def test_jobs_using_pytest_or_just_install_pinned_just_on_path():
    """Every CI job running pytest or just must install pinned just, update GITHUB_PATH, and verify it."""
    jobs = _workflow()["jobs"]
    matched_jobs = []

    for job_id, job in jobs.items():
        steps = job.get("steps", [])
        uses_pytest_or_just = any(
            re.search(r"\b(pytest|just)\b", _non_comment_lines(step.get("run", "")))
            for step in steps
        )
        if not uses_pytest_or_just:
            continue
        matched_jobs.append(job_id)

        install_indices = [
            i for i, step in enumerate(steps)
            if "just-1.40.0-x86_64-unknown-linux-musl.tar.gz" in step.get("run", "")
        ]
        assert install_indices, f"{job_id}: missing pinned just 1.40.0 install step"
        install_idx = install_indices[0]
        install_run = steps[install_idx]["run"]

        assert "$HOME/.local/bin" in install_run, f"{job_id}: just must install to $HOME/.local/bin"
        assert re.search(r"\b[0-9a-f]{64}\b", install_run), (
            f"{job_id}: just install step must pin a 64-hex sha256"
        )
        assert "sha256sum -c" in install_run, f"{job_id}: must verify tarball with sha256sum -c"
        assert install_run.index("sha256sum -c") < install_run.index("tar "), (
            f"{job_id}: sha256sum -c must run before tar extraction"
        )
        assert re.search(r'\$HOME/\.local/bin.*>>\s*"?\$GITHUB_PATH"?', install_run), (
            f"{job_id}: must append $HOME/.local/bin to $GITHUB_PATH"
        )

        later_runs = [
            _non_comment_lines(step.get("run", ""))
            for step in steps[install_idx + 1:]
        ]
        assert any(
            re.search(r"(?m)^\s*just\s+--version\b", run)
            for run in later_runs
        ), f"{job_id}: must run `just --version` in a separate later step"

    assert matched_jobs, "expected at least one CI job running pytest or just"


MAIN_PUSH = "github.event_name == 'push' && github.ref == 'refs/heads/main'"


def test_uv_cache_only_main_pushes_save():
    """2026-12-17: the uv cache may be restored by any run but saved only on a push to main,
    by exact key. uv caches wheels it built from sdists, which uv.lock hashes don't cover, so
    a PR-saved entry could feed a later main run (manager review of the CI uv cache PR)."""
    steps = [s for job in _workflow()["jobs"].values() for s in job.get("steps", [])]
    uses = [s for s in steps if "uses" in s]
    for s in uses:
        name = s["uses"]
        assert not name.startswith("actions/cache@"), "use actions/cache/restore + /save, not the combined action"
        if name.startswith("actions/cache/"):
            assert "restore-keys" not in s.get("with", {}), "exact key only"
        if name.startswith("actions/cache/save"):
            assert s.get("if", "").strip() == MAIN_PUSH
        if name.startswith("astral-sh/setup-uv") and s.get("with", {}).get("enable-cache"):
            assert str(s["with"].get("save-cache", "")).strip() == "${{ " + MAIN_PUSH + " }}"
    assert any(s["uses"].startswith("actions/cache/save") for s in uses)
    assert any(s["uses"].startswith("actions/cache/restore") for s in uses)
