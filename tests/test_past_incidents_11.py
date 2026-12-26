"""Regression tests for past incidents, round 11."""
import importlib.util
import os
import re
import subprocess
import tarfile
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _gate():
    spec = importlib.util.spec_from_file_location(
        "first_run_gate_p11", REPO / "features" / "product-quality" / "first_run_gate.py")
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    return gate


# HANDOFF: "2026-09-22 — first-run gate: git-visible copy (branch `fix/gate-copy-git-files`)"
# Cause: the gate copied the whole folder, so an ignored folder it couldn't read (a root-owned Docker volume)
# blocked it before anything ran. It now copies what git sees, including a brief that isn't committed yet.
def test_first_run_gate_copies_what_git_sees_past_an_unreadable_ignored_folder(tmp_path, monkeypatch):
    project, bin_dir, copied = tmp_path / "project", tmp_path / "bin", tmp_path / "copied.tar"
    (project / "docker-data").mkdir(parents=True)
    bin_dir.mkdir()
    (project / ".gitignore").write_text("docker-data/\n", encoding="utf-8")
    (project / "app.sh").write_text("echo hi\n", encoding="utf-8")
    (project / "docker-data" / "pg.conf").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(project)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(project), "add", "."], check=True, capture_output=True)
    (project / "PRODUCT.md").write_text("not committed yet\n", encoding="utf-8")
    fake = bin_dir / "docker"   # `docker cp - CONTAINER:/dir` reads the tar from stdin
    fake.write_text(f"#!/bin/sh\ncat > '{copied}'\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    (project / "docker-data").chmod(0)
    try:
        error, mode = _gate().copy_project(project, "cid")
    finally:
        (project / "docker-data").chmod(0o755)
    assert error is None
    assert mode == "git-files"
    with tarfile.open(copied) as tar:
        names = {n.removeprefix("./") for n in tar.getnames()}
    assert {"app.sh", "PRODUCT.md", ".gitignore"} <= names
    assert not [n for n in names if n.startswith("docker-data")]


# HANDOFF: "2026-07-31 (session 4) — fix(memweave): the sync was eating the corpus" (auto-maintain on Windows)
# Cause: the pysqlite3 wheel in this repo is for Linux only, but nothing said so, and `uv lock` failed on Windows.
def test_vendored_linux_wheels_are_only_asked_for_on_linux():
    sources = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["uv"]["sources"]
    linux_wheels = []
    for name, source in sources.items():
        for entry in source if isinstance(source, list) else [source]:
            path = entry.get("path", "")
            if path.endswith(".whl") and "linux" in path:
                linux_wheels.append(name)
                assert "sys_platform == 'linux'" in entry.get("marker", ""), name
    assert "pysqlite3" in linux_wheels


# HANDOFF: "What happened (2026-05-15 → 2026-05-20)"
# Cause: install.sh ended by running healthcheck.sh, which failed because the new MCP servers only connect after
# Claude restarts. The installer now ends by saying: restart, then run it.
def test_installer_leaves_the_healthcheck_for_after_the_restart():
    text = (REPO / "install.sh").read_text(encoding="utf-8")
    heredocs = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)^\s*\2$", re.S | re.M)
    code = [ln for ln in heredocs.sub("\n", text).splitlines() if not re.match(r"\s*(#|echo\b|printf\b)", ln)]
    assert not [ln for ln in code if "healthcheck.sh" in ln]
    last_words = [m.group(3) for m in heredocs.finditer(text)][-1]
    assert re.search(r"Restart Claude Code,.*bash healthcheck\.sh", last_words, re.S)
