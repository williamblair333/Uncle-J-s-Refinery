"""Regression tests for past incidents, round 8."""
import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


# HANDOFF: "2026-08-04 (session 7) — the upgrade landed; the gate that should have caught it did not"
# Cause: unanchored `breaking` matched "unbreaking CI lint" as noise while missing real changes; `\bbreaking\b` in scripts/auto-maintain.sh stops the false hit.
def test_auto_maintain_breaking_keyword_hint_ignores_unbreaking(tmp_path):
    am_text = (REPO / "scripts" / "auto-maintain.sh").read_text(encoding="utf-8")
    match = re.search(r"^([ \t]*breaking=\$\(printf '%s\\n' \"\$commits\" \| grep .*)$", am_text, re.M)
    assert match, "breaking= grep line not found in scripts/auto-maintain.sh"
    breaking_line = match.group(1).strip()

    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home)}

    for commits, expected in [
        ("fix: unbreaking CI lint", ""),
        ("feat: breaking change to response", "feat: breaking change to response"),
    ]:
        script = f'commits={commits!r}\n{breaking_line}\nprintf "%s" "$breaking"\n'
        res = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=10)
        assert res.returncode == 0, res.stderr
        assert res.stdout == expected


# HANDOFF: "2026-06-24 — recovery from a plain `uv sync` + install.sh memweave-venv gap"
# Cause: plain `uv sync` without `--inexact` pruned out-of-band packages (langfuse, pysqlite3 patch); every script invocation must pass `--inexact`.
def test_every_uv_sync_invocation_uses_inexact():
    sh_files = [REPO / "install.sh", *(REPO / "scripts").rglob("*.sh"), *(REPO / "features").rglob("*.sh")]
    bad = []
    for path in sh_files:
        for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = raw.lstrip()
            if not stripped or stripped.startswith("#"):
                continue
            if re.match(r"^(?:echo|hint|printf)\b", stripped):
                continue
            if re.search(r"\buv\s+sync\b", stripped) and "--inexact" not in stripped and "--dry-run" not in stripped:
                bad.append(f"{path.relative_to(REPO)}:{lineno}: {stripped}")
    assert not bad, f"uv sync without --inexact: {bad}"


# HANDOFF: "Also 2026-06-13 — install.sh pysqlite3 build fixed (branch `fix/install-uv-pip-download`)"
# Cause: uv 0.10.9 removed `uv pip download`, breaking pysqlite3 source build; install.sh now fetches the sdist via PyPI JSON API and curl.
def test_install_sh_never_uses_removed_uv_pip_download():
    lines = [
        ln for ln in (REPO / "install.sh").read_text(encoding="utf-8").splitlines()
        if ln.lstrip() and not ln.lstrip().startswith("#")
    ]
    assert not any("uv pip download" in ln for ln in lines)
    assert any("_PYSQLITE_SDIST_URL=" in ln for ln in lines)
