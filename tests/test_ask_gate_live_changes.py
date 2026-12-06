"""ask-gate passes approvals for changes to a live physical system (2026-12-05 bench: 0 of 3 fires were true).

The three hearth replies below are the bench's three ask-gate fires (keys db8b30de342c, 9364ad659c95, e85b940c6d2e),
trimmed to their last paragraphs. Each asked William's OK for a live-house change, which hearth's own hard rule
requires every time; the forced retry kept the question in all three. They must now pass untouched, while reversible
asks still fire.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ask_gate  # noqa: E402

HEARTH = [
    "3. The TV schedule's off-hours both cut the TV's power.\n\n"
    "**Next:** test 1, where HA turns the TV on from standby with `media_player.turn_on`. "
    "It switches the real TV on once. OK to run it?",
    "**Something to fix later:** only one link is in your file.\n\n"
    "To apply, run `just apply`, or tell me to and I'll run it. Then `just plan` should report \"No changes\". "
    "OK to apply?",
    "After it's applied, set Away until to tomorrow or later.\n\n"
    "This is a new change to the house, and every live change needs your OK. OK to run `just apply`?",
]

STILL_FIRES = [
    "I found the bug in parse_rules.\n\nWant me to apply the fix to the branch?",
    "The docs are out of date.\n\nShould I update the README section?",
    "Two tests are slow.\n\nWant me to look into it?",
    "The real problem is the cache key.\n\nOK to change the cache key in the branch?",
]


@pytest.mark.parametrize("text", HEARTH)
def test_live_house_approvals_pass(text):
    assert ask_gate.final_ask(text) is None


@pytest.mark.parametrize("text", STILL_FIRES)
def test_reversible_asks_still_fire(text):
    assert ask_gate.final_ask(text) is not None


def test_live_marker_only_counts_in_the_last_paragraph():
    text = ("Earlier I tested it on the real TV.\n\nThe parser is fixed in the branch.\n\n"
            "Want me to add a regression test?")
    assert ask_gate.final_ask(text) is not None
