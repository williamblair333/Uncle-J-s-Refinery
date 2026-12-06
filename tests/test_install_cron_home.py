"""install.sh's cron lines name the installing user's home, not a hard-coded one.

2026-12-04 (tc-vmh-02 hand-back): the reindex and auto-maintain lines said PATH=/home/bill/.local/bin, which
is wrong for user william on tc-vmh-02, so dcup and claude weren't on the cron PATH there.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def cron_block():
    text = (ROOT / "install.sh").read_text(encoding="utf-8")
    start = text.index('step "Setting up maintenance cron jobs"')
    return text[start:text.index("\ndone", start)]


def test_no_hard_coded_home_in_cron_lines():
    assert not re.search(r"/home/[A-Za-z0-9_.-]+/", cron_block())


def test_user_bin_comes_from_home():
    block = cron_block()
    for tag in ("uncle-j-jcodemunch-reindex", "uncle-j-auto-maintain", "uncle-j-jdocmunch-reindex"):
        line = next(l for l in block.splitlines() if tag in l)
        assert "PATH=$HOME/.local/bin:" in line, tag
    assert "CLAUDE_BIN=$HOME/.local/bin/claude" in block
