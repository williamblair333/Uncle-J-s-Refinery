"""qf_merge tier(): read .quality/tier the way the real files are written.

12-18: all 45 repos with a tier file write `tier: <level>` (e.g. `tier: tool`), but tier() took the first word, so
it read `tier:` and treated every repo as critical (waits for William's approval). The fixtures are real files
copied from Gitea (bill/Uncle-J-s-Refinery, jigsaw, write_well, spore) on 12-18.
"""
import base64
from pathlib import Path

import pytest

from scripts.qf_merge import qf_merge as m

FIXTURES = Path(__file__).parent / "fixtures" / "quality-tier"


@pytest.mark.parametrize("name, level", [
    ("bill__Uncle-J-s-Refinery.tier", "critical"),
    ("bill__spore.tier", "critical"),
    ("bill__jigsaw.tier", "tool"),
    ("bill__write_well.tier", "sketch"),
])
def test_real_tier_files(name, level):
    text = (FIXTURES / name).read_text()
    assert m.tier_of(text) == level
    item = {"content": base64.b64encode(text.encode()).decode()}
    assert m.tier(lambda path, missing=False: item, "/repos/bill/x") == level


@pytest.mark.parametrize("text, level", [
    ("tool\n", "tool"),
    ("# c\nsketch\n", "sketch"),
    ("tier: tool\n", "tool"),
    ("tier:sketch\n", "sketch"),
    ("tier:   tool   # comment\n", "tool"),
    ("tier: critical\n", "critical"),
    ("tier: tools\n", "critical"),          # typo: fail closed
    ("tier: tool sketch\n", "critical"),    # two values: fail closed
    ("level: tool\n", "critical"),          # wrong key: fail closed
    ("tags: [public]\ntier: tool\n", "critical"),   # only the first line counts, as before
    ("", "critical"),
], ids=["bare-tool", "bare-sketch", "key-tool", "key-nospace", "key-comment", "key-critical", "typo",
        "two-values", "wrong-key", "tier-not-first", "empty"])
def test_forms(text, level):
    assert m.tier_of(text) == level


def test_missing_file_is_critical():
    assert m.tier(lambda path, missing=False: None, "/repos/bill/x") == "critical"
