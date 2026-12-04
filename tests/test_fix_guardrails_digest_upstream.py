"""fix-guardrails-digest.sh against hook shapes it may meet, without needing guardrails installed.

tc-vmh-02 (2026-12-01) installed current upstream claude-guardrails, whose rewritten scan-commit.sh no longer has
the `if [[ -z "$ADDED" ]]; then` anchor but masks sha256 digests itself; the script then said "anchor not found,
patch by hand" and the install warned. These fixtures are small stand-ins for each shape, not upstream's file.
"""
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIX = REPO / "scripts" / "fix-guardrails-digest.sh"

# Upstream after e6c89b9: the digest view masks the hex after sha256 to "<sha256>" (stand-in for its sed line).
UPSTREAM_NATIVE = """#!/usr/bin/env bash
DIGEST="$(printf %s "$X" | LC_ALL=C sed -E -e "s/sha256(: ?|=|-| [\\"'])[[:xdigit:]]+/<sha256>/g")"
exit 0
"""
# Upstream before e6c89b9: the anchor the carve-out is inserted before.
UPSTREAM_OLD = """#!/usr/bin/env bash
ADDED="$(echo "$DIFF")"
if [[ -z "$ADDED" ]]; then
  exit 0
fi
"""
# Neither shape: something new upstream that we don't know.
UNKNOWN = """#!/usr/bin/env bash
SCAN="$(echo "$DIFF")"
exit 0
"""


def _run(hook, *args):
    return subprocess.run(["bash", str(FIX), *args, str(hook)], capture_output=True, text=True)


def _hook(tmp_path, text):
    hook = tmp_path / "scan-commit.sh"
    hook.write_text(text)
    hook.chmod(0o755)
    return hook


def test_upstream_native_exemption_is_ok_and_untouched(tmp_path):
    hook = _hook(tmp_path, UPSTREAM_NATIVE)
    for args in ((), ("--check",)):
        r = _run(hook, *args)
        assert r.returncode == 0, r.stderr
        assert "exempts sha256 digests upstream" in r.stdout
    assert hook.read_text() == UPSTREAM_NATIVE
    assert not (tmp_path / "scan-commit.sh.bak").exists()


def test_old_upstream_still_gets_the_carve_out(tmp_path):
    hook = _hook(tmp_path, UPSTREAM_OLD)
    assert _run(hook, "--check").returncode == 1
    assert _run(hook).returncode == 0
    text = hook.read_text()
    assert text.count("# refinery: fix-guardrails-digest") == 1
    assert text.index("# refinery: fix-guardrails-digest") < text.index('if [[ -z "$ADDED" ]]; then')
    assert _run(hook, "--check").returncode == 0


def test_unknown_shape_still_refuses(tmp_path):
    hook = _hook(tmp_path, UNKNOWN)
    r = _run(hook)
    assert r.returncode == 1
    assert "anchor not found" in r.stderr
    assert hook.read_text() == UNKNOWN
