"""scripts/memweave/mw_search.py: the hybrid weights and cutoff that let both exact phrases and paraphrases through.

2026-12-06: memweave's defaults (vector 0.7 / text 0.3, min_score 0.35) capped a keyword-only hit at 0.3, under the
cutoff. The chosen 0.6 / 0.4 with min_score 0.2 scored 77.5 % on exact-phrase probes and 53.3 % on paraphrases.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "scripts/memweave/mw_search.py").read_text(encoding="utf-8")


def constants():
    tree = ast.parse(SOURCE)
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Tuple):
            names = [t.id for t in node.targets[0].elts]
            if names == ["VECTOR_WEIGHT", "TEXT_WEIGHT", "MIN_SCORE"]:
                return [v.value for v in node.value.elts]
    raise AssertionError("VECTOR_WEIGHT, TEXT_WEIGHT, MIN_SCORE not found")


def test_weights_sum_to_one_and_cutoff_lets_either_channel_alone_through():
    vector, text, cutoff = constants()
    assert abs(vector + text - 1.0) < 1e-9
    # A strong hit from only one channel (score about 0.5 or more there) must clear the cutoff on its own.
    assert text * 0.6 > cutoff and vector * 0.4 > cutoff


def test_the_config_uses_them():
    assert "HybridConfig(vector_weight=VECTOR_WEIGHT, text_weight=TEXT_WEIGHT)" in SOURCE
    assert "min_score=MIN_SCORE" in SOURCE
