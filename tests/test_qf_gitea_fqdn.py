"""QF tools reach Gitea by name (https://gitea.home.arpa), not by the old IP URL.

William 2026-12-18: name, not IP, everywhere (Gitea moves to tc-vmh-01). #794 moved the
non-QF scripts; this covers the QF tools. docs/quality-framework/break_glass.py is a
protected path and moves in its own PR.
"""
import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Token lookups follow the URL: bill's gitea.home.arpa store entry answers 200 since cred-fqdn (12-18),
# so the old fixed IP key (and its QF_GITEA_CRED_* overrides) are gone.
CRED_INPUT = "protocol=https\nhost=gitea.home.arpa\n\n"


def fake_git(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    git = bindir / "git"
    git.write_text('#!/bin/sh\nif [ "$1 $2" = "credential fill" ]; then cat > "$CRED_IN"; '
                   'echo password=tok; exit 0; fi\nexit 1\n')
    git.chmod(0o755)
    return bindir


@pytest.mark.parametrize("url, expected", [
    (None, CRED_INPUT),
    ("http://127.0.0.1:9", "protocol=http\nhost=127.0.0.1:9\n\n"),
], ids=["default-name", "override-url"])
def test_break_glass_audit_token_key_follows_the_url(tmp_path, url, expected):
    sys.path.insert(0, str(ROOT / "tests"))
    try:
        from test_qf_break_glass_audit import make, run
    finally:
        sys.path.pop(0)
    env = make(tmp_path)
    env.update(GITEA_TOKEN="", CRED_IN=str(tmp_path / "cred-in"),
               PATH=f"{fake_git(tmp_path)}:{env['PATH']}",
               QF_GITEA_CRED_PROTOCOL="http", QF_GITEA_CRED_HOST="10.0.0.100:3000")  # retired: must be ignored
    env.pop("QF_AUDIT_GITEA", None)
    if url:
        env["QF_AUDIT_GITEA"] = url
    run(tmp_path, env)
    assert (tmp_path / "cred-in").read_text() == expected


@pytest.mark.parametrize("url, expected", [
    (None, CRED_INPUT),
    ("http://127.0.0.1:9/", "protocol=http\nhost=127.0.0.1:9\n\n"),
    ("https://bill@gitea.home.arpa/x", CRED_INPUT),
], ids=["default-name", "override-url", "userinfo"])
def test_drift_audit_token_key_follows_the_url(tmp_path, url, expected):
    # The real shell script; the fake git only records what credential fill was asked for.
    config = tmp_path / "onboard.toml"
    config.touch()
    env = {"PATH": f"{fake_git(tmp_path)}:/usr/bin:/bin", "HOME": str(tmp_path), "CRED_IN": str(tmp_path / "cred-in"),
           "QF_ONBOARD_CONFIG": str(config),
           "QF_DRIFT_STATE": str(tmp_path / "state"), "QF_DRIFT_ALERT": "true"}
    if url:
        env["QF_DRIFT_GITEA"] = url
    subprocess.run(["bash", str(ROOT / "scripts/qf-drift-audit.sh"), "--check"], env=env,
                   capture_output=True, text=True, timeout=60)
    assert (tmp_path / "cred-in").read_text() == expected


def test_drift_audit_missing_configured_token_fails(tmp_path):
    env = {"PATH": f"{fake_git(tmp_path)}:/usr/bin:/bin", "HOME": str(tmp_path), "CRED_IN": str(tmp_path / "cred-in"),
           "QF_DRIFT_STATE": str(tmp_path / "state"), "QF_DRIFT_ALERT": "true"}
    result = subprocess.run(["bash", str(ROOT / "scripts/qf-drift-audit.sh"), "--check"], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 1
    assert "drift token missing" in result.stdout + result.stderr
    assert not (tmp_path / "cred-in").exists()


def test_retired_overrides_are_gone():
    for rel in ("scripts/qf-break-glass-audit.sh", "scripts/qf-drift-audit.sh", "scripts/qf_approver/snapshot.py"):
        text = (ROOT / rel).read_text()
        assert "QF_GITEA_CRED_" not in text and "10.0.0.100" not in text, rel


def test_approver_snapshot_token_key_follows_the_url(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("qf_snapshot_fqdn", ROOT / "scripts/qf_approver/snapshot.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    seen = []

    def fake_run(cmd, input=None, **kw):
        seen.append(input)
        return subprocess.CompletedProcess(cmd, 0, stdout="password=tok\n", stderr="")

    monkeypatch.delenv("GITEA_TOKEN", raising=False)
    monkeypatch.setenv("QF_GITEA_CRED_HOST", "10.0.0.100:3000")   # retired: must be ignored
    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    assert mod.token(NAME) == "tok"
    assert mod.token("http://127.0.0.1:9") == "tok"
    assert seen == [CRED_INPUT, "protocol=http\nhost=127.0.0.1:9\n\n"]


NAME = "https://gitea.home.arpa"
OLD = "http://10.0.0.100:3000"
FILES = [
    "scripts/qf_merge/qf_merge.py",
    "scripts/qf_merge/qfmc.py",
    "scripts/qf_merge/README.md",
    "scripts/qf-break-glass-audit.sh",
    "scripts/qf_drift_audit.py",
    "scripts/qf_approver/approve.py",
    "scripts/qf_approver/snapshot.py",
]


@pytest.mark.parametrize("rel", FILES)
def test_qf_tool_defaults_to_gitea_name(rel):
    text = (ROOT / rel).read_text()
    assert OLD not in text, f"{rel} still uses {OLD}"
    assert NAME in text, f"{rel} does not default to {NAME}"

