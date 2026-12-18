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
# Token lookups must not follow the URL: bill's gitea.home.arpa store entry holds a
# secret the API rejects (401, 12-18); the working token sits under the IP key.
CRED_INPUT = "protocol=http\nhost=10.0.0.100:3000\n\n"


def fake_git(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    git = bindir / "git"
    git.write_text('#!/bin/sh\nif [ "$1 $2" = "credential fill" ]; then cat > "$CRED_IN"; '
                   'echo password=tok; exit 0; fi\nexit 1\n')
    git.chmod(0o755)
    return bindir


def test_break_glass_audit_token_key_is_not_the_url(tmp_path):
    sys.path.insert(0, str(ROOT / "tests"))
    try:
        from test_qf_break_glass_audit import make, run
    finally:
        sys.path.pop(0)
    env = make(tmp_path)
    env.update(GITEA_TOKEN="", CRED_IN=str(tmp_path / "cred-in"),
               PATH=f"{fake_git(tmp_path)}:{env['PATH']}")
    r = run(tmp_path, env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "cred-in").read_text() == CRED_INPUT


def test_approver_snapshot_token_key_is_not_the_url(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("qf_snapshot_fqdn", ROOT / "scripts/qf_approver/snapshot.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    seen = []

    def fake_run(cmd, input=None, **kw):
        seen.append(input)
        return subprocess.CompletedProcess(cmd, 0, stdout="password=tok\n", stderr="")

    monkeypatch.delenv("GITEA_TOKEN", raising=False)
    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    assert mod.token(NAME) == "tok"
    assert seen == [CRED_INPUT]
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


def test_drift_audit_token_key_documented():
    # The token is looked up under the store key 10.0.0.100:3000 on purpose: bill's
    # gitea.home.arpa store entry holds a secret the API rejects (12-18). The key must
    # stay explained so nobody "fixes" it without replacing that entry first.
    text = (ROOT / "scripts/qf-drift-audit.sh").read_text()
    assert "host=10.0.0.100:3000" in text
    assert "store key" in text
