"""QF tools reach Gitea by name (https://gitea.home.arpa), not by the old IP URL.

William 2026-12-18: name, not IP, everywhere (Gitea moves to tc-vmh-01). #794 moved the
non-QF scripts; this covers the QF tools. docs/quality-framework/break_glass.py is a
protected path and moves in its own PR.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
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
