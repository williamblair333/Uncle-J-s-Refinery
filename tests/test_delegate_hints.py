"""Every "fall back to" hint the delegate server returns names another provider, and every one outside
ask_codex's own failure names ask_codex.

2026-11-29 (autark): agy's tiers were spent and Heretic was down; the hint named only ask_heretic and
ask_local, so the session did everything itself and never tried Codex.
"""
import re
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "scripts" / "delegate" / "server.py"


def test_every_fall_back_hint_names_codex_or_is_codexs_own():
    hints = [line for line in SERVER.read_text().splitlines() if re.search(r"fall back to", line)]
    assert len(hints) >= 3, "found too few fall-back hints, so this test is looking in the wrong place"
    for line in hints:
        # ask_codex's own "limit spent" hint points at agy instead.
        assert "ask_codex" in line or "ask_agy" in line, line.strip()
    assert sum("ask_codex" in line for line in hints) >= 2, "agy's hints must name ask_codex"
