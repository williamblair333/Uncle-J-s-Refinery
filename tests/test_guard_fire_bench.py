import json
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import guard_fire_bench as gfb  # noqa: E402


def test_wilson_bounds():
    lo, hi = gfb.wilson(5, 20)
    assert 0.1 < lo < 0.25 < hi < 0.5
    assert gfb.wilson(0, 0) == (0.0, 0.0)
    assert gfb.wilson(0, 10)[0] == 0.0


def test_rate_table_uses_each_guards_matcher():
    rows = {r["guard"]: r for r in gfb.rate_table(
        Counter({"grep-guard": 10, "edit-surface-guard": 3}),
        Counter({"Bash": 200, "Edit": 40, "Write": 20}))}
    assert rows["grep-guard"]["fire_rate"] == 10 / 200
    assert rows["edit-surface-guard"]["watched_calls"] == 60
    assert rows["surface-write-guard"]["fires"] == 0


def test_score_false_share_ignores_unsure():
    labels = [{"guard": "grep-guard", "label": l, "after": "complied"} for l in ("TRUE", "TRUE", "FALSE", "UNSURE")]
    [row] = gfb.score(labels)
    assert (row["true"], row["false"], row["unsure"]) == (2, 1, 1)
    assert row["false_share"] == 1 / 3
    assert row["after"] == {"complied": 4}


def test_fires_counts_blocked_lines_in_window(tmp_path):
    log = tmp_path / "hook-blocks.log"
    log.write_text(
        "2026-12-01 10:00:00 BLOCKED grep-guard cmd=x session=s1\n"
        "2026-12-01 10:00:01 ALLOWED grep-guard cmd=x session=s1\n"
        "2020-01-01 10:00:00 BLOCKED grep-guard cmd=x session=s1\n"
        "not a log line\n")
    since = gfb.datetime(2026, 11, 1).timestamp()
    assert gfb.fires(log, since) == Counter({"grep-guard": 1})


def test_sample_refuses_to_write_inside_the_repo(capsys):
    assert gfb.main(["sample", "--out", str(REPO / "bench" / "x.jsonl")]) == 2
    assert "inside the repo" in capsys.readouterr().err


def _bash(cmd):
    return "Bash: " + json.dumps({"command": cmd})


def test_joined_ok_file_detail_must_name_the_edited_file():
    edit = 'Edit: {"file_path": "/repo/scripts/a.py", "old_string": "x"}'
    assert gfb.joined_ok({"project": "file=/repo/scripts/a.py", "blocked": edit})
    assert not gfb.joined_ok({"project": "file=/repo/scripts/b.py", "blocked": edit})
    # An edit-surface-guard line joined to a Bash grep is a wrong join.
    assert not gfb.joined_ok({"project": "file=/repo/scripts/a.py", "blocked": _bash("grep -n x tests/t.py")})


def test_joined_ok_cmd_detail_matches_the_command_start():
    blocked = _bash("cd /repo && grep -n make_sandbox -A40 scripts/hook_bench.py | head -70")
    assert gfb.joined_ok({"project": "cmd=cd /repo && grep -n make_sandbox -A40 scripts/hook_bench.py | head",
                          "blocked": blocked})
    assert not gfb.joined_ok({"project": "cmd=cat > /repo/hooks/x.py <<'EOF'", "blocked": blocked})


def test_joined_ok_accepts_a_reason_word_before_cmd():
    blocked = _bash("cd /repo && sed -i 's/a/b/' scripts/x.sh")
    assert gfb.joined_ok({"project": "bash-writes-surface cmd=cd /repo && sed -i 's/a/b/' scripts/x.sh",
                          "blocked": blocked})


def test_join_report_counts_per_guard():
    evs = [{"guard": "grep-guard", "project": "cmd=ls", "blocked": _bash("ls -la")},
           {"guard": "grep-guard", "project": "cmd=cat a", "blocked": _bash("ls")},
           {"guard": "other-guard", "project": "cmd=ls", "blocked": _bash("ls")}]
    assert gfb.join_report(evs) == {"grep-guard": (1, 2)}


def test_score_cli_prints_a_table(tmp_path, capsys):
    labels = tmp_path / "labels.jsonl"
    labels.write_text(json.dumps({"guard": "grep-guard", "label": "FALSE", "after": "detoured"}) + "\n")
    assert gfb.main(["score", "--labels", str(labels)]) == 0
    assert "| grep-guard | 0 | 1 | 0 | 100%" in capsys.readouterr().out


def test_fires_counts_the_rotated_archives_too(tmp_path):
    log = tmp_path / "hook-blocks.log"
    log.write_text("2026-12-26 10:00:00 BLOCKED stall-guard rule=x cmd=x session=s1\n")
    (tmp_path / "hook-blocks.log.20261225").write_text(
        "2026-12-20 10:00:00 BLOCKED stall-guard rule=x cmd=x session=s1\n" * 3)
    since = gfb.datetime(2026, 12, 12).timestamp()
    assert gfb.fires(log, since) == Counter({"stall-guard": 4})
    assert "starts at 2026-12-20" in gfb.log_gap(log, since)
    assert gfb.log_gap(log, gfb.datetime(2026, 12, 21).timestamp()) == ""
    assert "no refusals" in gfb.log_gap(tmp_path / "none.log", since)


def test_a_guard_on_every_tool_is_divided_by_every_call():
    rows = {r["guard"]: r for r in gfb.rate_table(Counter({"credential-guard": 3}), Counter({"Bash": 200, "Read": 100}))}
    assert rows["credential-guard"]["fire_rate"] == 3 / 300


def test_joined_ok_credential_guard_names_the_tool_and_the_match():
    assert gfb.joined_ok({"project": "tool=Bash match=/root", "blocked": _bash("grep -n /root HANDOFF.md")})
    assert not gfb.joined_ok({"project": "tool=Bash match=/root", "blocked": _bash("ls")})
    assert not gfb.joined_ok({"project": "tool=Read match=/root", "blocked": _bash("grep -n /root HANDOFF.md")})
