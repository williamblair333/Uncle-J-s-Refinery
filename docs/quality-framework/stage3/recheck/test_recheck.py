"""Tests for the QF 3.4 random re-check (recheck.py). Synthetic inputs only."""
import hashlib
import importlib.util
import json
import math
from multiprocessing import Pool
from pathlib import Path
import random
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("recheck", HERE / "recheck.py")
rc = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = rc
spec.loader.exec_module(rc)

REPO, PR, BASE, BASE2 = "owner/figs", 18, "a" * 40, "b" * 40


def fixed(byte):
    return lambda n: bytes([byte]) * n


# --- population and sample size -------------------------------------------------------------------

def test_population_is_sorted_unique_figure_names():
    paths = ["figures/b/build.mjs", "figures/a/SOURCE.md", "figures/b/evidence.toml",
             "scripts/x.py", "figures/README.md", "figuresx/c/y", "figures/c/sub/z.txt"]
    assert rc.figures_changed(paths) == ["a", "b", "c"]


def test_population_ignores_paths_outside_root():
    assert rc.figures_changed(["README.md", ".quality/tier", "scripts/figures/a/x"]) == []


@pytest.mark.parametrize("n,k", [(0, 0), (1, 1), (4, 1), (5, 1), (6, 2), (10, 2), (11, 3)])
def test_sample_size(n, k):
    assert rc.sample_size(n) == k
    if n:
        assert k == max(1, math.ceil(n / 5))


# --- seed and draw ----------------------------------------------------------------------------------

def test_seed_is_sha256_of_tagged_fields():
    nonce = "ab" * 16
    want = hashlib.sha256(f"qf-recheck/2|{REPO}|{PR}|{BASE}|{nonce}".encode()).hexdigest()
    assert rc.make_seed(REPO, PR, BASE, nonce) == want


def test_seed_changes_with_each_field():
    nonce = "ab" * 16
    s = rc.make_seed(REPO, PR, BASE, nonce)
    assert s != rc.make_seed(REPO, PR + 1, BASE, nonce)
    assert s != rc.make_seed(REPO, PR, BASE2, nonce)
    assert s != rc.make_seed(REPO, PR, BASE, "cd" * 16)
    assert s != rc.make_seed("other/repo", PR, BASE, nonce)


def test_draw_matches_documented_formula_and_is_sorted():
    pop = [f"f{i:02d}" for i in range(11)]
    seed = rc.make_seed(REPO, PR, BASE, "ab" * 16)
    want = sorted(random.Random(int(seed, 16)).sample(sorted(pop), 3))
    assert rc.draw(pop, seed, 3) == want
    assert rc.draw(list(reversed(pop)), seed, 3) == want


def test_draw_k_zero_is_empty():
    assert rc.draw(["a"], "0" * 64, 0) == []


# --- ledger and nonce ---------------------------------------------------------------------------------

def test_no_ledger_entry_means_no_nonce_until_runner_writes_one(tmp_path):
    led = rc.Ledger(tmp_path / "recheck.jsonl")
    assert led.find_nonce(REPO, PR, BASE) is None
    n = led.nonce(REPO, PR, BASE, rand=fixed(7))
    assert n == "07" * 16
    assert led.find_nonce(REPO, PR, BASE) == n
    recs = led.read()
    assert len(recs) == 1 and recs[0]["kind"] == "nonce" and recs[0]["nonce"] == n


def test_nonce_is_sticky_per_pr_and_base(tmp_path):
    led = rc.Ledger(tmp_path / "recheck.jsonl")
    n1 = led.nonce(REPO, PR, BASE, rand=fixed(1))
    assert led.nonce(REPO, PR, BASE, rand=fixed(2)) == n1
    assert led.nonce(REPO, PR, BASE2, rand=fixed(3)) == "03" * 16
    assert led.nonce(REPO, PR + 1, BASE, rand=fixed(4)) == "04" * 16
    assert len([r for r in led.read() if r["kind"] == "nonce"]) == 3


def test_nonce_default_source_is_128_bits(tmp_path):
    n = rc.Ledger(tmp_path / "l.jsonl").nonce(REPO, PR, BASE)
    assert len(n) == 32 and int(n, 16) >= 0


def _race(path):
    return rc.Ledger(Path(path)).nonce(REPO, PR, BASE)


def test_nonce_under_concurrent_first_runs_is_one_value(tmp_path):
    p = str(tmp_path / "l.jsonl")
    with Pool(6) as pool:
        got = pool.map(_race, [p] * 12)
    assert len(set(got)) == 1
    assert len([r for r in rc.Ledger(Path(p)).read() if r["kind"] == "nonce"]) == 1


def test_ledger_append_is_one_json_line(tmp_path):
    p = tmp_path / "l.jsonl"
    led = rc.Ledger(p)
    led.append({"kind": "check", "x": 1})
    led.append({"kind": "check", "x": 2})
    lines = p.read_bytes().splitlines()
    assert [json.loads(line)["x"] for line in lines] == [1, 2]


def test_ledger_append_refuses_a_torn_last_line(tmp_path):
    # Codex review: inserting a newline kept the fragment forever and changed old snapshots' hash.
    p = tmp_path / "l.jsonl"
    p.write_bytes(b'{"kind": "check", "x": 1}\n{"kind": "ch')
    before = p.read_bytes()
    with pytest.raises(rc.RecheckError):
        rc.Ledger(p).append({"kind": "check", "x": 2})
    with pytest.raises(rc.RecheckError):
        rc.Ledger(p).nonce(REPO, PR, BASE)
    assert p.read_bytes() == before


def test_ledger_lines_split_on_lf_only(tmp_path):
    p = tmp_path / "l.jsonl"
    p.write_bytes(b'{}\r{}\n')  # a bare CR inside one JSONL line is not a line break
    with pytest.raises(rc.RecheckError):
        rc.Ledger(p).read()


def test_malformed_nonce_record_is_an_error(tmp_path):
    for bad in [{}, {"nonce": None}, {"nonce": ""}, {"nonce": False}, {"nonce": "ab" * 15}, {"nonce": "AB" * 16}]:
        p = tmp_path / "l.jsonl"
        rec = {"kind": "nonce", "repo": REPO, "pr": PR, "base": BASE, "ts": 1}
        rec.update(bad)
        p.write_text(json.dumps(rec) + "\n")
        with pytest.raises(rc.RecheckError):
            rc.Ledger(p).nonce(REPO, PR, BASE, rand=fixed(9))


def test_unreadable_ledger_line_is_an_error(tmp_path):
    p = tmp_path / "l.jsonl"
    p.write_text('{"kind":"nonce"}\nnot json\n')
    with pytest.raises(rc.RecheckError):
        rc.Ledger(p).read()


# --- plan: sticky draws, fresh figures, 100% after FAIL, N=0 -------------------------------------------

def draw_rec(sample, population, base=BASE, pr=PR):
    """The runner records each draw before any review starts (Codex review: an interrupted run lost a draw)."""
    return {"kind": "draw", "ts": 1765530000, "repo": REPO, "pr": pr, "base": base, "head": "c" * 40,
            "population": sorted(population), "sample": sorted(sample), "mode": "sample"}


def check_rec(figure, population, verdict="PASS", base=BASE, pr=PR):
    rec = full_check(figure, verdict, "numeral-missing" if verdict == "FAIL" else "-")
    rec.update(pr=pr, base=base, population=sorted(population), n=len(population))
    return rec


def test_plan_none_when_no_figures():
    p = rc.plan([], REPO, PR, BASE, "ab" * 16, [])
    assert p["mode"] == "none" and p["sample"] == []


def test_plan_first_run_draws_one_in_five():
    pop = [f"f{i}" for i in range(6)]
    nonce = "ab" * 16
    p = rc.plan([], REPO, PR, BASE, nonce, pop)
    assert p["mode"] == "sample"
    assert p["seed"] == rc.make_seed(REPO, PR, BASE, nonce)
    assert p["sample"] == rc.draw(pop, p["seed"], 2)


def test_plan_same_inputs_same_draw():
    pop = [f"f{i}" for i in range(9)]
    a = rc.plan([], REPO, PR, BASE, "ab" * 16, pop)
    b = rc.plan([], REPO, PR, BASE, "ab" * 16, pop)
    assert a == b


def test_plan_sticky_on_new_head_and_rebase():
    pop = [f"f{i}" for i in range(5)]
    first = rc.plan([], REPO, PR, BASE, "ab" * 16, pop)
    drawn = first["sample"][0]
    entries = [draw_rec([drawn], pop)]
    # rebase: new base and nonce, same population -> the drawn figure stays, nothing is swapped out
    later = rc.plan(entries, REPO, PR, BASE2, "cd" * 16, pop)
    assert later["sample"] == [drawn]


def test_plan_new_figures_drawn_among_new_ones_only():
    pop = [f"f{i}" for i in range(5)]
    entries = [draw_rec(["f0"], pop)]
    grown = pop + [f"g{i}" for i in range(6)]
    p = rc.plan(entries, REPO, PR, BASE, "ab" * 16, grown)
    new = sorted(set(grown) - set(pop))
    extra = [f for f in p["sample"] if f != "f0"]
    assert "f0" in p["sample"]
    assert extra == rc.draw(new, p["seed"], 2)


def test_plan_interrupted_run_keeps_every_drawn_figure():
    pop = [f"f{i}" for i in range(10)]
    entries = [draw_rec(["f2", "f7"], pop), check_rec("f2", pop)]  # runner died before reviewing f7
    p = rc.plan(entries, REPO, PR, BASE, "ab" * 16, pop)
    assert p["sample"] == ["f2", "f7"]


def test_plan_tops_up_to_one_in_five_when_drawn_figures_leave():
    pop = [f"f{i:02d}" for i in range(50)]
    drawn = pop[:10]
    entries = [draw_rec(drawn, pop)]
    now = [f for f in pop if f not in drawn[1:]]  # 41 left, one of them drawn before
    p = rc.plan(entries, REPO, PR, BASE, "ab" * 16, now)
    assert len(p["sample"]) == rc.sample_size(41) == 9
    assert drawn[0] in p["sample"]
    assert p == rc.plan(entries, REPO, PR, BASE, "ab" * 16, now)


def test_plan_sticky_figure_dropped_from_pr_is_not_checked():
    entries = [draw_rec(["f0"], ["f0", "f1"])]
    p = rc.plan(entries, REPO, PR, BASE, "ab" * 16, ["f1"])
    assert "f0" not in p["sample"]
    assert p["sample"] == ["f1"]  # never empty while the population isn't


def test_plan_full_after_fail():
    pop = [f"f{i}" for i in range(7)]
    entries = [check_rec("f3", pop, verdict="FAIL")]
    p = rc.plan(entries, REPO, PR, BASE, "ab" * 16, pop)
    assert p["mode"] == "full" and p["sample"] == sorted(pop)


def test_plan_fail_applies_after_a_rebase():
    pop = [f"f{i}" for i in range(7)]
    entries = [check_rec("f3", pop, verdict="FAIL", base=BASE)]
    assert rc.plan(entries, REPO, PR, BASE2, "cd" * 16, pop)["mode"] == "full"


def test_plan_other_prs_fail_forces_that_figure_only():
    # A figure that last FAILED in any PR of the repo is always checked when it appears again
    # (a new PR can't escape a FAIL by luck of the draw).
    pop = [f"f{i}" for i in range(7)]
    entries = [check_rec("f3", pop, verdict="FAIL", pr=PR + 1)]
    p = rc.plan(entries, REPO, PR, BASE, "ab" * 16, pop)
    assert p["mode"] == "sample" and "f3" in p["sample"] and len(p["sample"]) < len(pop)


def test_plan_later_pass_clears_the_forced_figure():
    pop = [f"f{i}" for i in range(7)]
    entries = [check_rec("f3", pop, verdict="FAIL", pr=PR + 1), check_rec("f3", pop, pr=PR + 1)]
    entries[1]["ts"] += 60
    p = rc.plan(entries, REPO, PR, BASE, "ab" * 16, pop)
    assert p == rc.plan([], REPO, PR, BASE, "ab" * 16, pop)


def test_plan_malformed_history_is_an_error():
    pop = ["f0", "f1"]
    for bad in [{"pr": "18"}, {"population": 42}, {"population": "f0f1"}, {"population": [[]]},
                {"figure": []}, {"repo": None}, {"verdict": "MAYBE"}]:
        rec = check_rec("f0", pop)
        rec.update(bad)
        with pytest.raises(rc.RecheckError):
            rc.plan([rec], REPO, PR, BASE, "ab" * 16, pop)


def test_plan_ignores_nonce_records():
    pop = ["f0", "f1"]
    entries = [{"kind": "nonce", "repo": REPO, "pr": PR, "base": BASE, "nonce": "ab" * 16}]
    assert rc.plan(entries, REPO, PR, BASE, "ab" * 16, pop) == rc.plan([], REPO, PR, BASE, "ab" * 16, pop)


# --- verdict mapping ---------------------------------------------------------------------------------

def ans(n="yes", e="yes", s="yes", code="-"):
    return {"numerals": n, "exploded": e, "sheet": s, "code": code, "reason": "r"}


def test_outcome_all_yes_is_pass():
    assert rc.outcome(ans()) == ("PASS", "-")


def test_outcome_no_is_fail_with_code():
    assert rc.outcome(ans(n="no", code="numeral-missing")) == ("FAIL", "numeral-missing")


def test_outcome_unsure_is_fail_unsure_even_with_no():
    assert rc.outcome(ans(n="no", e="unsure", code="numeral-missing")) == ("FAIL", "unsure")


def test_outcome_unknown_code_or_value_is_error():
    assert rc.outcome(ans(n="no", code="made-up")) == ("ERROR", "malformed")
    assert rc.outcome(ans(n="maybe")) == ("ERROR", "malformed")
    assert rc.outcome({"numerals": "yes"}) == ("ERROR", "malformed")
    assert rc.outcome("not a dict") == ("ERROR", "malformed")


def test_outcome_fail_needs_a_fail_code():
    assert rc.outcome(ans(s="no", code="-")) == ("ERROR", "malformed")


def test_outcome_pass_needs_dash_code_and_string_values():
    assert rc.outcome(ans(code="numeral-missing")) == ("ERROR", "malformed")
    assert rc.outcome(ans(code="checker-down")) == ("ERROR", "malformed")
    assert rc.outcome(ans(n=[])) == ("ERROR", "malformed")
    assert rc.outcome(ans(code={})) == ("ERROR", "malformed")


def test_population_refuses_names_that_break_a_table_row():
    for bad in ["figures/a b/x", "figures/a|b/x", "figures/.hidden/x", "figures/a\nb/x"]:
        with pytest.raises(rc.RecheckError):
            rc.figures_changed([bad])


def test_reason_codes_cover_the_design_list():
    for code in ("numeral-missing", "numeral-extra", "part-unlabelled", "exploded-incomplete",
                 "sheet-1.84", "unsure", "checker-down", "malformed", "no-figures", "no-spec",
                 "log-mismatch", "pin-mismatch"):
        assert code in rc.REASON_CODES


# --- pinned inputs ---------------------------------------------------------------------------------

def test_pin_matches_manifest_hash(tmp_path):
    body = b'{"10": "base"}'
    (tmp_path / "numerals.json").write_bytes(body)
    (tmp_path / "evidence.toml").write_text(
        f'schema = "x"\n[hashes]\nnumerals = "{hashlib.sha256(body).hexdigest()}"\n')
    assert rc.pin_ok(tmp_path, "numerals.json", "evidence.toml", "hashes.numerals")
    (tmp_path / "numerals.json").write_bytes(b'{"10": "lid"}')
    assert not rc.pin_ok(tmp_path, "numerals.json", "evidence.toml", "hashes.numerals")


def test_pin_missing_file_or_key_is_false(tmp_path):
    (tmp_path / "evidence.toml").write_text('[hashes]\nother = "x"\n')
    assert not rc.pin_ok(tmp_path, "numerals.json", "evidence.toml", "hashes.numerals")
    (tmp_path / "numerals.json").write_text("{}")
    assert not rc.pin_ok(tmp_path, "numerals.json", "evidence.toml", "hashes.numerals")


def test_pin_bad_manifest_is_false(tmp_path):
    (tmp_path / "numerals.json").write_text("{}")
    (tmp_path / "evidence.toml").write_text("not = = toml")
    assert not rc.pin_ok(tmp_path, "numerals.json", "evidence.toml", "hashes.numerals")


# --- repo log: render and the prefix rule ----------------------------------------------------------------

def full_check(figure, verdict="PASS", code="-"):
    return {"kind": "check", "ts": 1765530000, "repo": REPO, "pr": PR, "base": BASE, "head": "c" * 40,
            "nonce": "ab" * 16, "seed": "d" * 64, "n": 3, "k": 1, "population": ["a", "b", "c"],
            "figure": figure, "checker": "heretic@" + "e" * 12, "numerals": "yes", "exploded": "yes",
            "sheet": "yes", "verdict": verdict, "code": code, "prompt": "f" * 64}


def write_ledger(path, recs):
    path.write_text("".join(json.dumps(r) + "\n" for r in recs))


def test_render_row_has_short_hashes_and_no_free_text():
    rec = full_check("a")
    rec["reason"] = "SECRET SPEC TEXT"
    row = rc.render_row(rec)
    assert row.startswith("| ") and row.endswith(" |")
    assert "SECRET" not in row
    assert "ab" * 6 in row and "d" * 12 in row and "d" * 13 not in row
    assert " a " in row and "PASS" in row


def test_render_row_for_no_figures():
    rec = full_check(None, "PASS", "no-figures")
    rec.update(n=0, k=0, population=[], checker="-", numerals="-", exploded="-", sheet="-", prompt="-")
    row = rc.render_row(rec)
    assert "no-figures" in row and "PASS" in row


def test_render_log_skips_nonce_records_and_hashes_ledger(tmp_path):
    p = tmp_path / "l.jsonl"
    recs = [{"kind": "nonce", "repo": REPO, "pr": PR, "base": BASE, "nonce": "ab" * 16},
            full_check("a"), full_check("b", "FAIL", "numeral-missing")]
    write_ledger(p, recs)
    text = rc.render_log(p)
    data = p.read_bytes()
    assert f"lines=3 sha256={hashlib.sha256(data).hexdigest()}" in text
    assert sum(1 for line in text.splitlines() if line == rc.render_row(recs[1])) == 1
    assert sum(1 for line in text.splitlines() if line == rc.render_row(recs[2])) == 1
    assert "ab" * 16 not in text  # the full nonce stays in the ledger


def test_check_log_current_copy_passes(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a")])
    assert rc.check_log(rc.render_log(p), p) == (True, "-")


def test_check_log_behind_copy_passes(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a")])
    old = rc.render_log(p)
    write_ledger(p, [full_check("a"), full_check("b")])
    assert rc.check_log(old, p) == (True, "-")


def test_check_log_missing_copy_passes_but_blank_copy_fails(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a")])
    assert rc.check_log(None, p) == (True, "-")  # no copy yet: behind
    for blank in ["", " ", "\n\t\n"]:
        assert rc.check_log(blank, p) == (False, "log-mismatch")


def test_check_log_zero_line_render_passes(tmp_path):
    p = tmp_path / "l.jsonl"
    p.write_bytes(b"")
    zero = rc.render_log(p)
    write_ledger(p, [full_check("a")])
    assert rc.check_log(zero, p) == (True, "-")


def test_check_log_crlf_copy_fails(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a")])
    assert rc.check_log(rc.render_log(p).replace("\n", "\r\n"), p) == (False, "log-mismatch")


def test_check_log_huge_line_count_is_a_mismatch(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a")])
    text = rc.render_log(p).replace("lines=1 ", "lines=" + "9" * 5000 + " ")
    assert rc.check_log(text, p) == (False, "log-mismatch")


def test_check_log_invalid_record_in_prefix_is_a_mismatch(tmp_path):
    p = tmp_path / "l.jsonl"
    bad = full_check("a")
    bad["checker"] = "free text | with a pipe"
    write_ledger(p, [bad])
    assert rc.check_log("# QF re-check log\n", p) == (False, "log-mismatch")
    with pytest.raises(rc.RecheckError):
        rc.render_log(p)


def test_render_row_refuses_fields_outside_their_schema():
    for key, value in [("figure", "A | B"), ("checker", "anything else"), ("ts", None), ("ts", 10 ** 30),
                       ("numerals", "maybe"), ("seed", "zz"), ("figure", ["a"])]:
        rec = full_check("a")
        rec[key] = value
        with pytest.raises(rc.RecheckError):
            rc.render_row(rec)


def test_check_log_edited_row_fails(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a", "FAIL", "numeral-missing")])
    text = rc.render_log(p).replace("FAIL", "PASS")
    assert rc.check_log(text, p) == (False, "log-mismatch")


def test_check_log_extra_row_fails(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a")])
    text = rc.render_log(p) + rc.render_row(full_check("z")) + "\n"
    assert rc.check_log(text, p) == (False, "log-mismatch")


def test_check_log_rows_without_header_fail(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a")])
    assert rc.check_log(rc.render_row(full_check("a")) + "\n", p) == (False, "log-mismatch")


def test_check_log_rewritten_ledger_fails(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a", "FAIL", "numeral-missing")])
    text = rc.render_log(p)
    write_ledger(p, [full_check("a")])  # history rewritten under the copy
    assert rc.check_log(text, p) == (False, "log-mismatch")


def test_cli_plan_records_the_draw_once_and_never_prints_the_nonce(tmp_path, capsys):
    led, changed = tmp_path / "l.jsonl", tmp_path / "changed.txt"
    changed.write_text("figures/a/x\nfigures/b/y\nREADME.md\n")
    argv = ["plan", "--ledger", str(led), "--repo", REPO, "--pr", str(PR), "--base", BASE,
            "--head", "c" * 40, "--changed", str(changed)]
    assert rc.main(argv) == 0
    out1 = capsys.readouterr().out
    assert rc.main(argv) == 0
    out2 = capsys.readouterr().out
    first = json.loads(out1)
    assert first == json.loads(out2)
    assert set(first) == {"mode", "sample", "n", "k"}
    assert first["n"] == 2 and len(first["sample"]) == 1
    recs = rc.Ledger(led).read()
    assert [r["kind"] for r in recs] == ["nonce", "draw"]
    nonce, seed = recs[0]["nonce"], recs[1].get("seed", "")
    assert nonce[:8] not in out1 and (not seed or seed[:8] not in out1)
    assert recs[1]["sample"] == first["sample"] and recs[1]["population"] == ["a", "b"]


def test_cli_record_validates_then_appends(tmp_path):
    led, rec = tmp_path / "l.jsonl", tmp_path / "rec.json"
    rec.write_text(json.dumps(full_check("a", "FAIL", "made-up")))
    assert rc.main(["record", "--ledger", str(led), "--record", str(rec)]) == 2
    assert not led.exists() or rc.Ledger(led).read() == []
    rec.write_text(json.dumps(full_check("a")))
    assert rc.main(["record", "--ledger", str(led), "--record", str(rec)]) == 0
    assert rc.Ledger(led).read()[0]["figure"] == "a"


def test_cli_check_log_exit_codes(tmp_path, capsys):
    led, log = tmp_path / "l.jsonl", tmp_path / "recheck-log.md"
    write_ledger(led, [full_check("a")])
    assert rc.main(["check-log", "--ledger", str(led), "--log", str(log)]) == 0  # missing copy: behind
    log.write_text(rc.render_log(led).replace("PASS", "FAIL"))
    assert rc.main(["check-log", "--ledger", str(led), "--log", str(log)]) == 1
    assert capsys.readouterr().out.strip().endswith("log-mismatch")
    log.write_bytes(rc.render_log(led).replace("\n", "\r\n").encode())  # no newline translation on read
    assert rc.main(["check-log", "--ledger", str(led), "--log", str(log)]) == 1


def test_cli_record_refuses_bad_schema(tmp_path):
    led, rec = tmp_path / "l.jsonl", tmp_path / "rec.json"
    for key, value in [("pr", "18"), ("repo", None), ("population", "ab"), ("ts", 10 ** 30),
                       ("code", []), ("verdict", "PASS "), ("checker", "x | y")]:
        r = full_check("a")
        r[key] = value
        rec.write_text(json.dumps(r))
        assert rc.main(["record", "--ledger", str(led), "--record", str(rec)]) == 2
    assert not led.exists() or rc.Ledger(led).read() == []


def test_cli_deeply_nested_record_is_a_clean_error(tmp_path):
    led, rec = tmp_path / "l.jsonl", tmp_path / "rec.json"
    rec.write_text("[" * 100000 + "]" * 100000)
    assert rc.main(["record", "--ledger", str(led), "--record", str(rec)]) == 2


def test_check_log_lost_ledger_fails(tmp_path):
    p = tmp_path / "l.jsonl"
    write_ledger(p, [full_check("a")])
    text = rc.render_log(p)
    p.unlink()
    assert rc.check_log(text, p) == (False, "log-mismatch")
