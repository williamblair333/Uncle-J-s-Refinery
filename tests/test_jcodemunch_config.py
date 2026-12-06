"""The repo's .jcodemunch.jsonc parses and keeps the duplicate trees out of the code index.

2026-12-05: council/ (290 MB of copied repo trees, git-excluded only via .git/info/exclude, which the indexer
doesn't read) took the top of 33 of 40 code recall probes; excluding it moved code recall@5 from 10 % to 55 %.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_jsonc(text: str) -> dict:
    # Strip // comments that aren't inside strings (the file has none in strings), then trailing commas.
    no_comments = re.sub(r"(?m)^\s*//.*$|(?<=[,{\[\s])//.*$", "", text)
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", no_comments))


def test_config_parses_and_excludes_duplicate_trees():
    cfg = _load_jsonc((ROOT / ".jcodemunch.jsonc").read_text(encoding="utf-8"))
    patterns = cfg["extra_ignore_patterns"]
    for needed in ("council/", "council-pilot/", ".claude/worktrees/", "bench/recall-probes-*.json"):
        assert needed in patterns, needed


def test_config_only_tightens():
    """A project config may only tighten settings: this one must hold nothing but ignore patterns."""
    cfg = _load_jsonc((ROOT / ".jcodemunch.jsonc").read_text(encoding="utf-8"))
    assert set(cfg) == {"extra_ignore_patterns"}
