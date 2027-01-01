import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
_spec = importlib.util.spec_from_file_location(
    "standards_check", REPO / "features" / "product-quality" / "standards_check.py")
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)
# The hook and the printed command run plain `python3`, not the venv's.
needs_host_yaml = pytest.mark.skipif(
    subprocess.run(["python3", "-c", "import yaml"], capture_output=True).returncode != 0,
    reason="python3 on PATH can't import yaml (PyYAML)")
HOOK = REPO / "features" / "product-quality" / "hooks" / "product-md-check.sh"

GOOD = """# Standards — demo

What a senior practitioner would already have in place.

```yaml
phase: early QA
standards:
  - id: bench-per-system
    area: QA
    bar: Every system has a bench suite that builds its own state in under 60 s
    why: fixes are proven on forced events, not live luck
    status: open
    evidence: no bench for siege or diplomacy
  - id: ci-on-push
    area: release
    bar: Every push runs the full suite
    why: regressions are caught before merge
    status: done
    evidence: ci.yml
  - id: one-command-run
    area: release
    bar: One command starts everything
    why: anyone can reproduce a run
    status: partial
    evidence: just up
  - id: crash-capture
    area: QA
    bar: Every crash leaves a dump and a log
    why: no crash is diagnosed from memory
    status: open
    evidence: dumps are not collected
```
"""


def project(tmp_path, text=GOOD, justfile="up:\n    echo up\n", files=("ci.yml",)):
    (tmp_path / "STANDARDS.md").write_text(text)
    if justfile is not None:
        (tmp_path / "justfile").write_text(justfile)
    for f in files:
        (tmp_path / f).write_text("x")
    return tmp_path


def test_load_returns_phase_and_items_in_rank_order(tmp_path):
    data = sc.load(project(tmp_path))
    assert data["phase"] == "early QA"
    assert [s["id"] for s in data["standards"]] == ["bench-per-system", "ci-on-push",
                                                    "one-command-run", "crash-capture"]


def test_valid_file_has_no_problems(tmp_path):
    p = project(tmp_path)
    assert sc.validate(sc.load(p), p) == []


def test_done_item_with_missing_evidence_is_a_false_claim(tmp_path):
    p = project(tmp_path, files=())  # ci.yml absent
    problems = sc.validate(sc.load(p), p)
    assert any("ci-on-push" in x and "false claim" in x for x in problems)


def test_partial_item_naming_a_missing_just_recipe_is_a_false_claim(tmp_path):
    p = project(tmp_path, justfile="down:\n    echo down\n")
    problems = sc.validate(sc.load(p), p)
    assert any("one-command-run" in x and "false claim" in x for x in problems)


def test_open_item_evidence_is_free_text(tmp_path):
    p = project(tmp_path)
    assert not any("bench-per-system" in x for x in sc.validate(sc.load(p), p))


# mtw2 (2026-10-31): evidence is written as a path followed by notes. The leading path
# is the claim; prose after it must not turn a real path into a "false claim".
@pytest.mark.parametrize("evidence", [
    "ci.yml; covers push and PR, not tags",
    "ci.yml (push and PR)",
    "ci.yml, run on every push",
    "ci.yml",
])
def test_leading_path_with_notes_is_evidence(tmp_path, evidence):
    p = project(tmp_path, text=GOOD.replace("evidence: ci.yml", f"evidence: {evidence}"))
    assert not any("ci-on-push" in x for x in sc.validate(sc.load(p), p))


@pytest.mark.parametrize("evidence", [
    "missing.yml; covers push and PR",
    "missing.yml (push and PR)",
    "just nowhere",
])
def test_leading_path_that_does_not_exist_is_still_a_false_claim(tmp_path, evidence):
    p = project(tmp_path, text=GOOD.replace("evidence: ci.yml", f"evidence: {evidence}"))
    assert any("ci-on-push" in x and "false claim" in x for x in sc.validate(sc.load(p), p))


# spore (2026-12-26): seven items had their evidence in words only, and every session was told
# "false claim … not found". Nothing was claimed falsely; the message must say what to write.
@pytest.mark.parametrize("evidence", [
    "runs on every push",  # prose with no path at all is not evidence
    "tests cover it",      # a bare word that happens to be a directory is still prose
    "checked by hand " * 30,  # longer than a file name may be: this once crashed the check
])
def test_evidence_in_words_only_is_told_what_to_write(tmp_path, evidence):
    p = project(tmp_path, text=GOOD.replace("evidence: ci.yml", f"evidence: {evidence}"))
    said = [x for x in sc.validate(sc.load(p), p) if "ci-on-push" in x]
    assert len(said) == 1 and "repo file or `just <recipe>`" in said[0] and "false claim" not in said[0]
    assert len(said[0]) < 180


@pytest.mark.parametrize("evidence", [
    "just up (start, record)",
    "just up; start and record",
    '"`just up` starts and records"',  # gitea, 2027-01-01: refused as a false claim
    '"`just up now`, then a look"',
    '"`just up`"',
])
def test_just_recipe_with_notes_is_evidence(tmp_path, evidence):
    p = project(tmp_path, text=GOOD.replace("evidence: just up", f"evidence: {evidence}"))
    assert not any("one-command-run" in x for x in sc.validate(sc.load(p), p))


def test_a_missing_recipe_in_backticks_is_a_short_false_claim(tmp_path):
    p = project(tmp_path, text=GOOD.replace("evidence: just up", 'evidence: "`just nowhere` ' + "does it all " * 30 + '"'))
    said = [x for x in sc.validate(sc.load(p), p) if "one-command-run" in x]
    assert len(said) == 1 and "false claim" in said[0] and "just nowhere" in said[0] and len(said[0]) < 180


@pytest.mark.parametrize("field", ["id", "bar", "status"])
def test_missing_required_field_is_named(tmp_path, field):
    text = GOOD.replace(f"    {field}: " if field != "id" else "  - id: crash-capture\n",
                        "    x_removed: " if field != "id" else "  - x_removed: 1\n", 1)
    p = project(tmp_path, text=text)
    assert any(field in x for x in sc.validate(sc.load(p), p))


def test_unknown_status_is_a_problem(tmp_path):
    p = project(tmp_path, text=GOOD.replace("status: open", "status: wip", 1))
    assert any("wip" in x for x in sc.validate(sc.load(p), p))


IDEAS = """  - id: pareto-failures
    idea: Classify failures by cause and fix the biggest class first
    from: manufacturing
    test: tag last week's failures from the log
    kill: causes spread too evenly to rank
    status: untested
"""


def _ideas_text(ideas=IDEAS):
    head, sep, tail = GOOD.rpartition("```\n")
    return head + "ideas:\n" + ideas + sep + tail


def test_valid_ideas_list_has_no_problems(tmp_path):
    p = project(tmp_path, text=_ideas_text())
    assert sc.validate(sc.load(p), p) == []


def test_load_returns_ideas(tmp_path):
    data = sc.load(project(tmp_path, text=_ideas_text()))
    assert [i["id"] for i in data["ideas"]] == ["pareto-failures"]


def test_file_without_ideas_loads_empty_ideas(tmp_path):
    assert sc.load(project(tmp_path))["ideas"] == []


@pytest.mark.parametrize("field", ["idea", "from", "test", "kill"])
def test_idea_missing_hypothesis_field_is_named(tmp_path, field):
    ideas = "\n".join(l for l in IDEAS.splitlines() if not l.strip().startswith(f"{field}:")) + "\n"
    p = project(tmp_path, text=_ideas_text(ideas))
    problems = sc.validate(sc.load(p), p)
    assert any("pareto-failures" in x and f"'{field}'" in x for x in problems)


def test_idea_unknown_status_is_a_problem(tmp_path):
    p = project(tmp_path, text=_ideas_text(IDEAS.replace("untested", "maybe")))
    assert any("maybe" in x for x in sc.validate(sc.load(p), p))


def test_ideas_not_a_list_is_a_problem(tmp_path):
    p = project(tmp_path, text=_ideas_text("  pareto: yes\n"))
    assert any("ideas" in x for x in sc.validate(sc.load(p), p))


def test_summary_counts_untested_ideas(tmp_path):
    out = sc.summary(project(tmp_path, text=_ideas_text()))
    assert "1 idea untested" in out.splitlines()[0]


def test_summary_without_ideas_says_nothing_about_ideas(tmp_path):
    assert "idea" not in sc.summary(project(tmp_path)).splitlines()[0]


def test_summary_lists_open_and_partial_gaps_in_rank_order_capped(tmp_path):
    out = sc.summary(project(tmp_path), top=2)
    lines = out.splitlines()
    assert "3 open of 4" in lines[0] and "early QA" in lines[0]
    assert "bench-per-system" in out and "one-command-run" in out
    assert "crash-capture" not in out  # rank 3 of the gaps, cut by top=2
    assert out.index("bench-per-system") < out.index("one-command-run")


def test_summary_puts_false_claims_first(tmp_path):
    out = sc.summary(project(tmp_path, files=()), top=5)
    assert out.splitlines()[0].startswith("standards:") and "false claim" in out.splitlines()[0]


def test_summary_without_file_points_at_the_skill(tmp_path):
    out = sc.summary(tmp_path)
    assert "no STANDARDS.md" in out and "expert-bar" in out


def test_summary_with_unparseable_yaml_is_one_line(tmp_path):
    out = sc.summary(project(tmp_path, text="```yaml\nstandards: [\n```\n"))
    assert len(out.splitlines()) == 1 and "cannot parse" in out


def test_summary_without_pyyaml_degrades_to_one_line(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "yaml", None)
    out = sc.summary(project(tmp_path))
    assert len(out.splitlines()) == 1 and "PyYAML" in out


def test_check_cli_exits_nonzero_on_problems(tmp_path):
    p = project(tmp_path, files=())
    r = subprocess.run([sys.executable, str(REPO / "features/product-quality/standards_check.py"),
                        "--check", str(p)], capture_output=True, text=True)
    assert r.returncode == 1 and "false claim" in r.stdout + r.stderr


def _git_project(tmp_path, with_standards, with_product=True):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    if with_product:
        (tmp_path / "PRODUCT.md").write_text("# p\n")
    if with_standards:
        project(tmp_path)
    return tmp_path


@needs_host_yaml
def test_session_start_hook_prints_gaps_and_never_fails(tmp_path):
    p = _git_project(tmp_path, with_standards=True)
    r = subprocess.run(["bash", str(HOOK)], cwd=p, capture_output=True, text=True)
    assert r.returncode == 0 and "bench-per-system" in r.stdout


@needs_host_yaml
def test_session_start_hook_prints_gaps_without_product_md(tmp_path):
    # mtw2 (2026-10-31): STANDARDS.md but no PRODUCT.md; its gaps must still open the session
    p = _git_project(tmp_path, with_standards=True, with_product=False)
    r = subprocess.run(["bash", str(HOOK)], cwd=p, capture_output=True, text=True)
    assert r.returncode == 0 and "product-brief" in r.stdout and "bench-per-system" in r.stdout


def test_session_start_hook_nudges_when_standards_missing(tmp_path):
    p = _git_project(tmp_path, with_standards=False)
    r = subprocess.run(["bash", str(HOOK)], cwd=p, capture_output=True, text=True)
    assert r.returncode == 0 and "expert-bar" in r.stdout


def test_repo_standards_md_parses_and_validates():
    # 2026-11-01: an unquoted "Gaps: skills" in an evidence line broke the YAML and
    # merged unnoticed; every session start then printed "cannot parse STANDARDS.md".
    data = sc.load(REPO)
    assert sc.validate(data, REPO) == []


# q63 item 5: the SessionStart notice was ~1 KB in 88% of sessions (#564). It is now one line, with the
# full list one command away, and that command is in the line itself.
@needs_host_yaml
def test_oneline_is_one_line_with_top_three_and_the_full_list_command(tmp_path):
    out = sc.oneline(project(tmp_path))
    assert "\n" not in out
    assert out.startswith("standards: 3 open of 4 (phase: early QA)")
    assert "top gaps: bench-per-system, one-command-run, crash-capture" in out
    assert "say which gap your next item moves" in out
    command = out.split("full list: ", 1)[1]
    listed = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=30)
    assert listed.returncode == 0, listed.stderr
    assert "crash-capture [" in listed.stdout and "bench-per-system [" in listed.stdout


# business and rhcsa-lab (2026-12-26): one ": " inside a value hid the whole gap list for weeks,
# and the message named neither the line nor the fix.
def test_a_broken_line_is_named_with_the_fix(tmp_path):
    text = GOOD.replace("evidence: ci.yml", "evidence: ci.yml; tried it: works")
    p = project(tmp_path, text=text)
    n = next(i for i, ln in enumerate(text.splitlines(), 1) if "tried it" in ln)
    said = sc.oneline(p)
    assert f"line {n}:" in said and "double quotes" in said and "\n" not in said


def test_oneline_problems_and_missing_file_stay_one_line(tmp_path):
    assert "\n" not in sc.oneline(project(tmp_path, files=()))
    assert "false claim" in sc.oneline(project(tmp_path, files=()))
    assert "\n" not in sc.oneline(tmp_path / "nowhere")


def test_full_list_shows_every_gap(tmp_path):
    out = sc.summary(project(tmp_path), top=None)
    assert all(g in out for g in ("bench-per-system", "one-command-run", "crash-capture"))


def test_session_start_hook_prints_one_standards_line(tmp_path):
    hook = Path(__file__).resolve().parents[1] / "features/product-quality/hooks/product-md-check.sh"
    p = project(tmp_path)
    (p / "PRODUCT.md").write_text("x\n")
    subprocess.run(["git", "init", "-q"], cwd=p, check=True)
    out = subprocess.run(["bash", str(hook)], cwd=p, capture_output=True, text=True, timeout=60).stdout
    standards = [ln for ln in out.splitlines() if ln.startswith("standards:") or ln.startswith("  ")]
    assert len(standards) == 1, out


@pytest.fixture
def bare_python3(tmp_path):
    """A stack copy whose `python3` on PATH has no PyYAML, as on a fresh machine (2026-12-29)."""
    stack, bin_dir = tmp_path / "stack", tmp_path / "bin"
    shutil.copytree(REPO / "features/product-quality", stack / "features/product-quality")
    shim(bin_dir / "python3", f'exec "{sys.executable}" -S "$@"')
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    env.pop("PYTHONPATH", None)
    assert subprocess.run(["python3", "-c", "import yaml"], env=env, capture_output=True).returncode != 0
    (tmp_path / "p").mkdir()
    p = _git_project(tmp_path / "p", with_standards=True)

    def run(*command):
        return subprocess.run(command, cwd=p, env=env, capture_output=True, text=True, timeout=60)
    run.stack = stack
    run.hook = stack / "features/product-quality/hooks/product-md-check.sh"
    run.script = stack / "features/product-quality/standards_check.py"
    return run


def shim(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


def test_python3_without_pyyaml_uses_the_stack_venv(bare_python3):
    shim(bare_python3.stack / ".venv/bin/python", f'exec "{sys.executable}" "$@"')
    out = bare_python3("bash", str(bare_python3.hook)).stdout
    assert "top gaps: bench-per-system" in out, out
    # the command that line prints, and an exit code passed through
    listed = bare_python3("sh", "-c", out.split("full list: ", 1)[1])
    assert listed.returncode == 0 and "crash-capture [" in listed.stdout, listed.stderr
    assert bare_python3("python3", str(bare_python3.script), "--check", "/nonexistent").returncode == 2


def test_no_python_with_pyyaml_names_the_fix(bare_python3):
    shim(bare_python3.stack / ".venv/bin/python", f'exec "{sys.executable}" -S "$@"')
    r = bare_python3("bash", str(bare_python3.hook))
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("standards:"))
    assert r.returncode == 0 and f"run install.sh in {bare_python3.stack}" in line


@pytest.mark.parametrize("second_run", ['exec "{py}" -S "$@"', "kill -9 $$"])
def test_a_switch_that_fails_happens_once_and_still_names_the_fix(bare_python3, second_run):
    # the probe passes, then the script gets no PyYAML after all, or the python dies
    runs = bare_python3.stack / "runs"
    shim(bare_python3.stack / ".venv/bin/python",
         f'[ "$1" = -I ] && exit 0\necho run >> "{runs}"\n' + second_run.format(py=sys.executable))
    r = bare_python3("python3", str(bare_python3.script), "--oneline", ".")
    assert "run install.sh in" in r.stdout and "Traceback" not in r.stderr, r.stderr
    assert len(r.stdout.splitlines()) == 1 and runs.read_text() == "run\n"
