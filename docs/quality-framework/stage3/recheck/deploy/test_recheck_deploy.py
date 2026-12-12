"""Offline checks for the QF 3.4 figure repository templates."""

import os
from pathlib import Path
import re
import shlex
import subprocess
import tomllib

import pytest
import yaml


DEPLOY = Path(__file__).resolve().parent
TEMPLATE = (DEPLOY / "qf-recheck.yml").read_text(encoding="utf-8")
WORKFLOW = yaml.safe_load(TEMPLATE)
JOB = WORKFLOW["jobs"]["recheck"]
STEPS = JOB["steps"]
JUDGE = (
    ".quality/recheck/recheck.py",
    ".quality/recheck/prompts/recheck.md",
    ".quality/review/review.py",
    ".quality/recheck.toml",
)


def test_status_and_runner():
    assert WORKFLOW["name"] == "QF recheck"
    assert WORKFLOW.get("on", WORKFLOW.get(True)) == ["pull_request"]
    assert set(WORKFLOW["jobs"]) == {"recheck"}
    assert JOB["runs-on"] == "qf-review"
    assert JOB["timeout-minutes"] == 50
    assert len(STEPS) == 4
    assert not re.search(r"docker|ci-qfgate|daemon[-_ ]socket", TEMPLATE, re.I)
    for item in [JOB, *STEPS]:
        assert not {"container", "services", "volumes", "uses", "continue-on-error"} & item.keys()


def test_repo_log_check_runs_after_a_failure():
    # Job 8029 (2026-12-12): the check step FAILed and the repo-log check was skipped.
    assert STEPS[3]["name"] == "verify the repo log"
    assert STEPS[3]["if"] == "always()"
    assert all("if" not in step for step in STEPS[:3])


def test_fetch_env():
    assert STEPS[0]["env"]["TOKEN"] == "${{ gitea.token }}"
    assert TEMPLATE.count("gitea.token") == 1
    assert 'http.extraHeader="$h" fetch' in STEPS[0]["run"]
    for step in STEPS[:3]:
        for var, field in (("REPO", "repository"), ("PR", "event.pull_request.number"),
                           ("BASE_SHA", "event.pull_request.base.sha"),
                           ("HEAD_SHA", "event.pull_request.head.sha")):
            assert step["env"][var] == "${{ gitea." + field + " }}"


def test_shell_and_data_boundaries():
    for step in STEPS:
        script = step["run"]
        assert "${{" not in script
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        assert not re.search(r"git checkout|\bpip\b|\buv |\bnpm\b|src/", script)
        assert not re.search(
            r"(?:^|[;&|\s/])(?:python[\d.]*|bash|sh|source|\.)\s+(?:-\S+\s+)*"
            r"""["']?(?:[^\s;|&]*/)?(?:input|head)/""",
            script.replace("\\\n", " "), re.I
        )
        assert not re.search(r"\b(?:cat|echo)\b.*plan\.json", script)
    assert TEMPLATE.count("plan.json") == 2
    archives = re.findall(r"git archive ([^|\n]+)", TEMPLATE)
    assert [args.strip() for args in archives] == [
        '"$BASE_SHA" .quality/recheck .quality/review .quality/recheck.toml',
        '"$HEAD_SHA" figures',
        '"$HEAD_SHA" .quality/recheck-william',
    ]
    # William's key is read from BASE only, never from the PR head.
    assert TEMPLATE.count("william.allowed_signers") == 4  # exists test, read, write target, check arg
    assert 'git cat-file blob "$BASE_SHA:.quality/william.allowed_signers"' in TEMPLATE
    assert "$HEAD_SHA:.quality/william" not in TEMPLATE


def test_judge_commands():
    common = '--repo "$REPO" --pr "$PR" --base "$BASE_SHA" --head "$HEAD_SHA"'
    ledger = "--ledger /run/qf-review/recheck.jsonl"
    expected = [
        f"plan {ledger} {common} --changed input/changed.txt > plan.json",
        "check --config judge/.quality/recheck.toml --quota-ledger /run/qf-review/review-quota.jsonl "
        f"{ledger} {common} --figures-root input/figures --plan-json plan.json "
        "--william-dir input/.quality/recheck-william "
        "--allowed-signers judge/.quality/william.allowed_signers --trees input/trees.txt",
        f"check-log {ledger} --log input/recheck-log.md",
    ]
    for step, command in zip(STEPS[1:], expected, strict=True):
        lines = step["run"].replace("\\\n", "").splitlines()
        assert len(lines) == 2 and lines[0] == "set -eu"
        assert shlex.split(lines[1]) == shlex.split(f"exec python3 -I -B judge/{JUDGE[0]} {command}")


def test_local_config():
    with (DEPLOY / "recheck.example.toml").open("rb") as source:
        config = tomllib.load(source)
    assert config["reviewer"] == "local"
    assert config["local"]["socket"] == "/run/qf-review/heretic.sock"
    assert config["quota"]["cloud_per_pr"] == config["quota"]["cloud_per_week"] == 0


@pytest.mark.parametrize("with_log,missing", [(True, None), (False, None), (False, JUDGE[1]), (False, JUDGE[3])])
def test_stage_base_and_head(tmp_path, with_log, missing):
    repo = tmp_path / "owner/figure.git"
    repo.mkdir(parents=True)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    def commit(label, paths):
        for name in paths:
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{label} {name}", encoding="utf-8")
        git("add", ".")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", label)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    figure = "figures/example/SOURCE.md"
    log = ".quality/recheck-log.md"
    paths = [*JUDGE, figure]
    base = commit("base", [p for p in paths if p != missing])
    git("switch", "-qc", "proposal")
    if with_log:
        paths.append(log)
    head = commit("head", paths)
    git("update-ref", "refs/pull/7/head", head)
    env = dict(os.environ, SERVER=str(tmp_path), REPO="owner/figure", TOKEN="dummy",
               PR="7", BASE_SHA=base, HEAD_SHA=head)
    result = subprocess.run(["bash", "-c", STEPS[0]["run"]], cwd=tmp_path, env=env,
                            capture_output=True, text=True)
    if missing:
        assert result.returncode == 2
        assert "ERROR qf-recheck: judge missing at base" in result.stdout
        return
    assert result.returncode == 0, result.stderr
    for path in JUDGE:
        assert (tmp_path / "judge" / path).read_text() == git("show", f"{base}:{path}")
    inputs = tmp_path / "input"
    assert (inputs / figure).read_text() == git("show", f"{head}:{figure}")
    assert (inputs / "changed.txt").read_text().splitlines() == sorted(paths)
    staged_log = inputs / "recheck-log.md"
    assert staged_log.exists() == with_log
    if with_log:
        assert staged_log.read_text() == git("show", f"{head}:{log}")
    assert (inputs / "trees.txt").read_text().strip() == git("ls-tree", head, "figures/")
    assert not (tmp_path / "judge" / ".quality" / "william.allowed_signers").exists()
    assert not (inputs / ".quality").exists()


def test_stage_william_key_from_base_and_statements_from_head(tmp_path):
    repo = tmp_path / "owner/figure.git"
    repo.mkdir(parents=True)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    def commit(label, files):
        for name, text in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        git("add", ".")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", label)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    signers = ".quality/william.allowed_signers"
    base = commit("base", {**{p: p for p in JUDGE}, signers: "BASE KEY\n", "figures/a/SOURCE.md": "a"})
    git("switch", "-qc", "proposal")
    stmt = ".quality/recheck-william/7-a.txt"
    head = commit("head", {signers: "HEAD KEY\n", stmt: "statement\n", stmt + ".sig": "sig\n",
                           "figures/a/SOURCE.md": "a2"})
    git("update-ref", "refs/pull/7/head", head)
    env = dict(os.environ, SERVER=str(tmp_path), REPO="owner/figure", TOKEN="dummy",
               PR="7", BASE_SHA=base, HEAD_SHA=head)
    result = subprocess.run(["bash", "-c", STEPS[0]["run"]], cwd=tmp_path, env=env,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "judge" / signers).read_text() == "BASE KEY\n"
    assert (tmp_path / "input" / stmt).read_text() == "statement\n"
    assert (tmp_path / "input" / (stmt + ".sig")).read_text() == "sig\n"
    assert not (tmp_path / "input" / signers).exists()
    assert (tmp_path / "input" / "trees.txt").read_text().strip() == git("ls-tree", head, "figures/")
