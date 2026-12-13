import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/repo_hygiene.py"
CODES = "S1 S4 S5 S7 T8 B2 B4 S2".split()
PROJECT = '[project.scripts]\napp = "app:main"\n'


def run(*args, status=0):
    result = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True)
    assert result.returncode == status, result.stderr
    return result


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "sample"
    subprocess.run(["git", "init", "-q", path], check=True)
    return path


def put(repo, name, text):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def checks(repo):
    row, = json.loads(run(repo, "--json").stdout)
    assert row["repo"] == repo.name and row["path"] == str(repo)
    assert list(row["checks"]) == CODES
    return row["checks"]


def test_all_pass(repo):
    put(repo, "Readme.md", "Private. All rights reserved.\n" + "line\n" * 9)
    put(repo, "changelog.d/feature", "added")
    put(repo, "Justfile", "ci *args:\n    ruff check\n")
    put(repo, ".gitea/workflows/test.yaml", "- run: just ci\n- run: gitleaks")
    put(repo, "pyproject.toml", PROJECT)
    put(repo, "src/app/main.py", 'flag = "--version"')
    subprocess.run(["git", "add", "src"], cwd=repo, check=True)
    assert all(c["result"] == "pass" and c["reason"] for c in checks(repo).values())
    header, row = run("--strict", repo).stdout.splitlines()
    assert header.split()[:9] == ["repo", *CODES]
    assert row.split() == ["sample", *(["PASS"] * 8), "8"]


def test_all_fail(repo):
    put(repo, "README", "line\n\n" * 9)
    put(repo, "NEWS", "")
    put(repo, "pyproject.toml", PROJECT)
    put(repo, "app/main.py", "# --version")
    put(repo, ".github/workflows/build.yml", "run: make build")
    results = checks(repo)
    assert all(c["result"] == "fail" for c in results.values())
    assert "no test step" in results["B2"]["reason"]
    assert results["B4"]["reason"] == "no secret scanner configured"
    assert len(run(repo, "--strict", status=1).stdout.splitlines()) == 10


def test_tracked_secret_overrides_scanner(repo):
    put(repo, ".pre-commit-config.yaml", "gitleaks")
    # Stage an empty blob by name without creating or reading a secret file.
    blob = subprocess.check_output(["git", "hash-object", "-w", "--stdin"], cwd=repo, input=b"")
    subprocess.run(["git", "update-index", "--add", "--cacheinfo",
                    "100644", blob.strip(), "nested/.env"], cwd=repo, check=True)
    result = checks(repo)["B4"]
    assert result["result"] == "fail" and ".env" in result["reason"]


def test_discovery(repo):
    put(repo.parent, "linked/.git", "gitdir: elsewhere")
    rows = json.loads(run("--root", repo.parent, "--json").stdout)
    assert [r["repo"] for r in rows] == ["sample"]
    assert rows[0]["checks"]["S2"]["result"] == "n/a"


def test_usage(tmp_path):
    assert run(tmp_path, status=2).stderr == f"repo_hygiene: {tmp_path}: not a git repository\n"
    assert run("--version").stdout == "repo_hygiene 1.0\n"
    assert "--strict" in run("--help").stdout


def test_alternatives(repo):
    put(repo, "CoPyInG.txt", "")
    put(repo, "NEWS.md", "news")
    put(repo, "Makefile", "test: build")
    put(repo, "pyproject.toml", PROJECT + "[tool.black]\n")
    put(repo, "app/__init__.py", "# --version")
    subprocess.run(["git", "add", "app"], cwd=repo, check=True)
    results = checks(repo)
    for code in ("S1", "S5", "S7", "T8", "S2"):
        assert results[code]["result"] == "pass"


def test_read_error(repo):
    (repo / "README.md").write_bytes(b"\xff")
    result = checks(repo)["S4"]
    assert result["result"] == "fail"
    assert "README.md" in result["reason"] and "decode" in result["reason"]


def test_exact_recipe_name(repo):
    put(repo, "justfile", "test-unit:\n    pytest\ntest:\n    just test-unit")
    assert checks(repo)["S7"]["result"] == "pass"


def test_invalid_git_marker(tmp_path):
    put(tmp_path, ".git", "invalid")
    assert "not a git repository" in run(tmp_path, status=2).stderr


def test_public_certificate_is_not_a_secret(repo):
    put(repo, "Justfile", "check:\n    gitleaks detect\n")
    put(repo, "roots/ca.pem", "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    subprocess.run(["git", "add", "roots"], cwd=repo, check=True)
    assert checks(repo)["B4"]["result"] == "pass"
    # Assembled at runtime so the repo's own leak scan never sees a key header in the tree.
    marker = "PRIVATE " + "KEY"
    put(repo, "roots/server.key", f"-----BEGIN {marker}-----\nMIIE\n-----END {marker}-----\n")
    subprocess.run(["git", "add", "roots"], cwd=repo, check=True)
    b4 = checks(repo)["B4"]
    assert b4["result"] == "fail" and "roots/server.key" in b4["reason"]
