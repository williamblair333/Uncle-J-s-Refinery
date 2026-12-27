"""scripts/delegate_plan.py: which helper gets a piece of work, and how its files are cut."""
import json

import pytest

from scripts import delegate_plan as dp

CARDS = {
    "min_accuracy": 0.75, "min_real": 8, "min_real_accuracy": 0.5, "fill": 0.5, "bytes_per_token": 3,
    "ladder": [
        {"model": "small", "call": "a", "window": 4000, "local": True, "web": False},
        {"model": "big", "call": "b", "window": 40000, "local": False, "web": True},
    ],
    "scores": {"small": {"code": {"1": [1, 1], "2": [1, 1], "3": [0, 2]}, "classify": {"2": [1, 4]}},
               "big": {"code": {"3": [1, 1]}, "classify": {"3": [1, 1]}}},
}


def pick(kind="code", level=2, sizes=(), **kw):
    return dp.plan(CARDS, kind, level, list(sizes), window=lambda c: c["window"], **kw)


@pytest.mark.parametrize("kw,model", [
    ({}, "small"),
    ({"level": 3}, "big"),                          # small got both hard ones wrong
    ({"kind": "classify"}, "big"),
    ({"kind": "reason"}, None),                     # nobody measured
    ({"web": True}, "big"),
    ({"failed": ["small"]}, "big"),
    ({"failed": ["small", "big"]}, None),
    ({"kind": "classify", "private": True}, None),  # never sent off the machine for being hard
    ({"sizes": [("f", 1001)], "private": True}, None),
    ({"sizes": [("f", 1001)]}, "big"),
    ({"brief": 5000}, "big"),
])
def test_route(kw, model):
    assert pick(**kw)["model"] == model


@pytest.mark.parametrize("tally,model", [
    ([3, 8], "big"),       # wrong more often than right on real work
    ([4, 8], "small"),
    ([0, 7], "small"),     # too few to judge by
])
def test_real_work_can_rule_a_model_out(tally, model):
    assert pick(real={("small", "code"): tally})["model"] == model


def test_real_work_on_another_kind_doesnt_count():
    assert pick(real={("small", "review"): [0, 20]})["model"] == "small"


def test_real_work_never_vouches_for_a_model_the_bench_failed():
    assert pick(level=3, real={("small", "code"): [20, 20]})["model"] == "big"


def test_verdicts_are_joined_to_calls():
    calls = [
        {"ts": 100, "backend": "codex", "model": "codex-default", "task": "code", "call_id": "a"},
        {"ts": 100, "backend": "agy", "model": "m", "task": "code", "call_id": "b"},
        {"ts": 10, "backend": "agy", "model": "m", "task": "code", "call_id": "old"},
        {"ts": 100, "backend": "agy", "model": "m", "task": "code", "call_id": "unchecked"},
        {"ts": 100, "backend": "agy", "model": "m", "task": "code"},
    ]
    verdicts = [{"call_id": "a", "passed": True}, {"call_id": "a", "passed": False},
                {"call_id": "b", "passed": True}, {"call_id": "old", "passed": False},
                {"passed": False}]
    assert dp.real_verdicts(calls, verdicts, since=50) == {("codex", "code"): [0, 1], ("m", "code"): [1, 1]}


def test_files_are_packed_in_order_and_none_is_lost():
    sizes = [("a", 600), ("b", 400), ("c", 1), ("d", 1000)]
    assert pick(sizes=sizes)["batches"] == [["a", "b"], ["c"], ["d"]]


def test_a_hard_failure_never_counts_against_easier_work():
    assert dp.evidence(CARDS["scores"]["small"], "code", 2)[:2] == (2, 2)
    assert dp.evidence(CARDS["scores"]["small"], "code", 3)[:2] == (0, 2)


def test_easy_results_alone_dont_vouch_for_harder_work():
    assert dp.evidence({"code": {"1": [1, 1]}}, "code", 3)[1] == 0


def test_easy_successes_dont_hide_failing_the_hard_question():
    scores = {"reason": {"1": [1, 1], "2": [2, 2], "3": [0, 1]}}
    assert dp.evidence(scores, "reason", 3) == (0, 1, [3])


def test_reason_names_the_levels_it_was_measured_at():
    assert pick(kind="classify", level=1)["skipped"][0]["why"] == "1 of 4 level 2 questions right on classify"


def test_moving_up_keeps_every_file_even_from_an_iterator():
    p = dp.plan(CARDS, "code", 2, iter([("a", 1500), ("b", 1)]), window=lambda c: c["window"])
    assert (p["model"], p["batches"]) == ("big", [["a", "b"]])


def test_a_partial_bench_run_keeps_the_other_scores(tmp_path, monkeypatch):
    copy = tmp_path / "cards.json"
    before = json.loads(dp.CARDS.read_text())
    copy.write_text(dp.CARDS.read_text())
    row = [{"model": "heretic", "kind": "code", "level": 2, "right": 7, "n": 9}]
    monkeypatch.setattr(dp, "CARDS", copy)
    monkeypatch.setattr(dp.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": json.dumps(row)}))
    dp.update_scores()
    before["scores"]["heretic"]["code"]["2"] = [7, 9]
    assert json.loads(copy.read_text()) == before


def test_local_only_folder_forces_private(tmp_path, monkeypatch, capsys):
    f = tmp_path / "plan.md"
    f.write_text("x")
    monkeypatch.setenv("DELEGATE_LOCAL_ONLY", str(tmp_path))
    dp.main(["--kind", "review", "--level", "3", "--json", str(f)])
    out = json.loads(capsys.readouterr().out)
    assert out["local_only"] == str(tmp_path)
    assert out["model"] in (None, "heretic")


def test_shipped_cards_name_every_ladder_model_once_and_have_scores():
    cards = json.loads(dp.CARDS.read_text())
    names = [c["model"] for c in cards["ladder"]]
    assert len(names) == len(set(names))
    assert set(cards["scores"]) >= {"heretic", "codex"}


@pytest.mark.parametrize("failed,hint", [([], "Pass task=lookup,"), (["small"], "Pass model=big, task=lookup,")])
def test_the_pick_says_how_to_get_the_answer_counted(monkeypatch, tmp_path, capsys, failed, hint):
    ladder = [{**CARDS["ladder"][0], "call": "ask_heretic"}, {**CARDS["ladder"][1], "call": "ask_agy"}]
    cards = {**CARDS, "ladder": ladder, "scores": {m: {"lookup": {"2": [1, 1]}} for m in ("small", "big")}}
    (tmp_path / "cards.json").write_text(json.dumps(cards))
    monkeypatch.setattr(dp, "CARDS", tmp_path / "cards.json")
    monkeypatch.setattr(dp, "CALLS", tmp_path / "none")
    monkeypatch.setattr(dp, "VERDICTS", tmp_path / "none")
    assert dp.main(["--kind", "lookup", *(x for m in failed for x in ("--failed", m))]) == 0
    assert hint in capsys.readouterr().out
