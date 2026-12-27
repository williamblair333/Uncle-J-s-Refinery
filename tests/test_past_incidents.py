"""Regression tests for past incidents that had no control (q42, picked from the incident-controls audit).

Each test reproduces the failure's shape against the current file. The helpers take the file's text, so the same
check can run against the pre-fix version from git (the red run recorded in the PR).
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _bash_function(text, name):
    return re.search(rf"^{name}\(\) {{\n.*?^}}\n", text, re.S | re.M).group(0)


# 1. HANDOFF "2026-12-02 — install-guardrails.sh fix (from a second machine)": a fresh install exited 127 at its first
#    `ok` call because step/ok/warn were never defined, so nothing got installed.
HELPERS = ("step", "ok", "warn", "bad", "fail", "hint", "info", "na", "die", "note", "has", "record_fail")


def undefined_helpers(text):
    defined = set(re.findall(r"^\s*([A-Za-z_]\w*)\s*\(\)\s*\{", text, re.M))
    used = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0] if not line.lstrip().startswith("#!") else ""
        for m in re.finditer(r"(?:^|&&|\|\||;|\bthen\b|\belse\b|\bdo\b|\$\()\s*([A-Za-z_]\w*)\b", line):
            if m[1] in HELPERS:
                used.add(m[1])
    return sorted(used - defined)


def test_install_guardrails_defines_every_helper_it_calls():
    text = (REPO / "install-guardrails.sh").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(?:source|\.)\s", text, re.M), "sources a file now: extend this test to read it"
    assert undefined_helpers(text) == []


# 2. HANDOFF "2026-08-08 — fix: jdocmunch-reindex .summary.json sidecar": the nightly doc reindex treated the
#    <name>.summary.json sidecar that index_local writes as a repo manifest and failed with KeyError 'owner'.
def reindex_plan_lines(script_text, idx, src, *more_args):
    body = re.search(r"^plan\(\) \{\n.*?<<'PY_EOF'\n(.*?)^PY_EOF\n", script_text, re.S | re.M).group(1)
    out = subprocess.run(["python3", "-c", body, str(idx), "3", *more_args], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return [line.split("\t") for line in out.stdout.splitlines() if line.strip()]


def test_doc_reindex_plan_never_treats_a_summary_sidecar_as_a_repo(tmp_path):
    idx, src = tmp_path / "idx", tmp_path / "src"
    idx.mkdir()
    src.mkdir()
    (src / "a.md").write_text("# a\n")
    manifest = {"index_version": 3, "source_root": str(src), "indexed_at": "2026-08-08T00:00:00"}
    (idx / "proj.json").write_text(json.dumps(manifest))
    (idx / "proj.summary.json").write_text(json.dumps(manifest))  # same indexed_at, as index_local writes it
    lines = reindex_plan_lines((REPO / "scripts/jdocmunch-reindex.sh").read_text(encoding="utf-8"), idx, src)
    names = [fields[1] for fields in lines if len(fields) > 1]
    assert "proj.summary" not in names
    assert "proj" in names


# 3. HANDOFF '2026-06-13 — "duckdb fail" root-caused (checkmark bug) + pysqlite3 wheel vendored': healthcheck grepped
#    U+2713 but `claude mcp list` prints U+2714, so six connected servers all read as down ("duckdb" first).
MCP_LIST = "".join(f"{n}: /bin/{n} - ✔ Connected\n"
                   for n in ("context7", "duckdb", "jcodemunch", "jdatamunch", "jdocmunch", "serena"))


def run_mcp_check(health_text, tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    claude = fake / "claude"
    claude.write_text("#!/bin/sh\nprintf '%s' \"$FAKE_MCP_LIST\"\n")
    claude.chmod(0o755)
    stubs = "".join(f'{h}() {{ echo "{h.upper()}: $*"; }}\n'
                    for h in ("step", "ok", "bad", "warn", "hint", "na", "record_fail"))
    script = stubs + "sleep() { :; }\nREPO_ROOT=/nowhere\n" + _bash_function(health_text, "check_mcp_connected") \
        + "check_mcp_connected\n"
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "PATH": f"{fake}:/usr/bin:/bin", "FAKE_MCP_LIST": MCP_LIST})
    return out.stdout


def test_health_reads_the_heavy_checkmark_claude_prints_as_connected(tmp_path):
    out = run_mcp_check((REPO / "healthcheck.sh").read_text(encoding="utf-8"), tmp_path)
    assert "RECORD_FAIL" not in out and "BAD" not in out, out
    assert "OK: all 6 configured stack server(s) Connected" in out


# 4. HANDOFF "Current state (2026-05-27) — plugin install automated, skill-link bug fixed": the Stop hook's
#    `skill-link.sh unlink` removed global skills too, so they vanished in every other project.
def run_skill_link(script_text, tmp_path):
    proj, home = tmp_path / "proj", tmp_path / "home"
    (proj / "scripts").mkdir(parents=True)
    (proj / "skills" / "local-one").mkdir(parents=True)
    (proj / "global-skills" / "global-one").mkdir(parents=True)
    home.mkdir()
    script = proj / "scripts" / "skill-link.sh"
    script.write_text(script_text)
    env = {**os.environ, "HOME": str(home)}
    for mode in ("link", "unlink"):
        subprocess.run(["bash", str(script), mode], env=env, capture_output=True, text=True, timeout=30, check=True)
    skills = home / ".claude" / "skills"
    return skills / "local-one", skills / "global-one"


def test_session_stop_unlinks_project_skills_but_keeps_global_ones(tmp_path):
    local, global_ = run_skill_link((REPO / "scripts/skill-link.sh").read_text(encoding="utf-8"), tmp_path)
    assert not local.is_symlink()
    assert global_.is_symlink()


# 5. CHANGELOG "2026-11-15 — just recipes pass arguments quoted" (no HANDOFF entry): `{{args}}` interpolated
#    unquoted, so autark's `just mail send` with "buddy's" in it broke the shell. mail, web2md, browser and
#    browser-show were fixed then; the other 48 variadic recipes were fixed on 2026-12-06 (q43). The list stays
#    empty: a new recipe must pass.
STILL_UNQUOTED: set[str] = set()


def recipes_broken_by_an_apostrophe(root):
    dump = subprocess.run(["just", "--dump", "--dump-format", "json"], cwd=root, capture_output=True, text=True,
                          check=True, timeout=60).stdout
    broken = set()
    for name, recipe in json.loads(dump)["recipes"].items():
        params = recipe["parameters"]
        if all(p["kind"] == "singular" for p in params):
            continue
        args = ["x" for p in params if p["kind"] == "singular" and p["default"] is None] + ["it's"]
        shown = subprocess.run(["just", "--dry-run", name, *args], cwd=root, capture_output=True, text=True,
                               timeout=60)
        if shown.returncode:
            continue
        if subprocess.run(["bash", "-n"], input=shown.stderr, capture_output=True, text=True).returncode:
            broken.add(name)
    return broken


@pytest.mark.skipif(shutil.which("just") is None, reason="just not installed")
def test_just_recipes_survive_an_apostrophe_in_an_argument():
    broken = recipes_broken_by_an_apostrophe(REPO)
    assert broken - STILL_UNQUOTED == set(), "new recipe breaks on an apostrophe: use [positional-arguments] + \"$@\""
    assert STILL_UNQUOTED - broken == set(), "fixed: take these off STILL_UNQUOTED"
    assert {"mail", "web2md", "browser", "browser-show"}.isdisjoint(broken)


def variadic_recipes_not_passed_as_words(root):
    dump = json.loads(subprocess.run(["just", "--dump", "--dump-format", "json"], cwd=root, capture_output=True,
                                     text=True, check=True, timeout=60).stdout)
    wrong = []
    for name, recipe in dump["recipes"].items():
        variadic = [p["name"] for p in recipe["parameters"] if p["kind"] != "singular"]
        if not variadic:
            continue
        body = json.dumps(recipe["body"]).replace(" ", "")
        if "positional-arguments" not in json.dumps(recipe.get("attributes", [])) \
                or any(f'["variable","{v}"]' in body for v in variadic):
            wrong.append(name)
    return sorted(wrong)


@pytest.mark.skipif(shutil.which("just") is None, reason="just not installed")
def test_variadic_recipes_pass_their_arguments_as_separate_words():
    # The dry run above can't see word splitting: `{{quote(args)}}` would pass `a b` and `c` as one argument. Every
    # variadic recipe must use [positional-arguments] and never interpolate the variadic parameter itself.
    assert variadic_recipes_not_passed_as_words(REPO) == []
