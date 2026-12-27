"""Offline regression tests for delegate_bench."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import delegate_bench as bench
from scripts.delegate import server


def saved(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


class DelegateBenchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.results = Path(directory.name) / "results.jsonl"
        self.patch(bench, "RESULTS", self.results)
        self.out = StringIO()
        self.err = StringIO()
        for capture in (redirect_stdout(self.out), redirect_stderr(self.err)):
            capture.__enter__()
            self.addCleanup(capture.__exit__, None, None, None)

    def patch(self, obj, name, value):
        replacement = patch.object(obj, name, value)
        replacement.start()
        self.addCleanup(replacement.stop)

    def test_cases(self):
        cases = bench.load_cases()
        assert len({c["id"] for c in cases}) == len(cases) == 28
        assert bench.Counter(c["kind"] for c in cases) == dict.fromkeys(
            ["extract", "classify", "lookup", "reason", "code"], 4) | {"review": 8}
        for c in cases:
            if c["kind"] != "code":
                assert bench.score(c, c["good"])[0] == "pass"
                assert bench.score(c, c["bad"])[0] == "fail"

    def require_sandbox(self):
        if not bench.shutil.which("bwrap"):
            self.skipTest("bubblewrap unavailable")
        probe = subprocess.run(["bwrap", "--unshare-all", "--die-with-parent",
                                "--ro-bind", "/usr", "/usr", "--ro-bind", "/lib", "/lib",
                                "--ro-bind", "/lib64", "/lib64", "/usr/bin/true"],
                               capture_output=True, timeout=10)
        if probe.returncode:
            self.skipTest(probe.stderr.decode())

    def test_selftest(self):
        self.require_sandbox()
        assert bench.main(["--selftest"]) == 0

    def test_ledger_answers(self):
        for case in bench.load_cases():
            if case["kind"] != "lookup":
                continue
            lines = case["prompt"].splitlines()
            entries = {}
            for line in lines[:-2]:
                index, bay, direction, units = line.split(" | ")
                value = int(units.split()[1])
                entries[int(index.split()[1])] = (bay[-1], value if direction == "in" else -value)
            assert len(entries) == case["generate"]["lines"]
            question = case["generate"]["question"]
            if question == "single":
                index = int(re.search(r"entry (\d+)", lines[-2])[1])
                value = abs(entries[index][1])
            elif question == "difference":
                value = abs(entries[453][1]) - abs(entries[83][1])
            elif question == "count":
                value = len([1 for b, v in entries.values() if b == "C" and v <= -70])
            else:
                value = sum(v for i, (b, v) in entries.items() if not i % 2 and b in {"B", "D"})
            assert case["good"] == f"ANSWER: {value}"

    def test_resume(self):
        replies = iter([{"error": "quota"}, {"text": "{"}, {"text": "wrong"}, {"text": "[]"}])
        self.patch(server, "run_ask_local", lambda prompt: next(replies))
        args = ["--model", "ask_local", "--case", "crates"]
        for extra in ([], [], [], ["--repeat", "2"], ["--redo"]):
            assert bench.main(args + extra) == 0
        assert [r["outcome"] for r in saved(self.results)] == ["no_reply", "fail", "fail", "fail"]
        rows = saved(self.results)
        self.results.write_text("".join(json.dumps(dict(r, case_hash="old")) + "\n" for r in rows))
        self.patch(server, "run_ask_local", lambda prompt: {"text": "[]"})
        bench.main(args)
        assert len(saved(self.results)) == 5

    def test_accounting(self):
        self.patch(server, "run_heretic", lambda prompt: {"ok": False, "error": "timeout"})
        bench.main(["--model", "heretic", "--kind", "extract"])
        rows = saved(self.results)
        assert len(rows) == 2 and all(r["error"] == "timeout" for r in rows)
        assert "stopped" in self.err.getvalue()
        bench.main(["--report"])
        out = self.out.getvalue()
        assert "-" in out and "%" not in out
        assert len(saved(self.results)) == 2
        group, = bench.summarize([dict(rows[0], outcome=o, seconds=i)
                                  for i, o in enumerate(["pass", "no_reply", "fail"])])
        assert (group["n"], group["accuracy"], group["no_reply"], group["median_seconds"]) == (2, .5, 1, 1)

    def test_pacing(self):
        self.patch(server, "run_agy", lambda *a, **kw: {
            "ok": False, "error": "agy_paced", "retry_after": 37})
        bench.main(["--model", "fiction", "--kind", "extract"])
        row, = saved(self.results)
        assert row["outcome"] == "no_reply"
        assert "37s" in self.err.getvalue()

    def test_empty_cwd(self):
        dirs = []

        def fake(prompt, cwd, **kwargs):
            path = Path(cwd)
            assert list(path.iterdir()) == [path / ".git"]
            assert (path / ".git").is_dir()
            assert path != bench.ROOT
            dirs.append((path, kwargs))
            return {"ok": True, "response": "```json\n" + bench.load_cases()[0]["good"] + "\n```"}

        self.patch(server, "run_codex", fake)
        self.patch(server, "run_agy", fake)
        bench.main(["--model", "codex", "--model", "fiction", "--case", "crates", "--repeat", "2"])
        assert len({p for p, _ in dirs}) == 4
        assert [kw for _, kw in dirs] == [{}, {}] + [{"model": "fiction", "task": None}] * 2
        assert all(not p.exists() for p, _ in dirs)
        assert all(r["outcome"] == "pass" for r in saved(self.results))

    def test_early_exit(self):
        self.require_sandbox()
        for code in ["import sys; sys.exit(0)", "print('ok')"]:
            assert bench.check_python(code, ["assert False"])[0] == "fail"

    def test_missing_bwrap(self):
        self.patch(bench.shutil, "which", lambda name: None)
        self.patch(bench.subprocess, "run", lambda *a, **kw: self.fail("unsafe launch"))
        assert bench.check_python("pass", []) == ("no_reply", "no sandbox")

    def test_review(self):
        c = next(c for c in bench.load_cases() if c["id"] == "windows")
        assert bench.score(c, '{"lines":[13,17,19]}')[0] == "pass"
        assert bench.score(c, '{"lines":[13,17,19,20]}')[0] == "fail"
        assert bench.score(c, '{"lines":null}')[0] == "fail"


def test_bold_answer_line_passes_and_wrong_one_fails():
    check = {"type": "answer", "expected": "72"}
    assert bench.matches(check, "work\n**ANSWER: 72**")
    assert not bench.matches(check, "work\n**ANSWER: 71**")
    assert not bench.matches(check, "ANSWER: 72\nor maybe not")
    assert bench.matches(check, "work\n## ANSWER: 72")


def test_code_inside_prose_is_format_and_wrong_code_still_fails():
    case = next(c for c in bench.load_cases() if c["id"] == "runs")
    if bench.score(case, case["good"])[0] == "no_reply":
        import pytest
        pytest.skip("bubblewrap can't run here")
    fence = "`" * 3
    good, bad = (f"Here it is:\n{fence}python\n{bench.unfence(case[k], 'python|py')}\n{fence}\nIt groups characters."
                 for k in ("good", "bad"))
    assert bench.score(case, good)[0] == "format"
    assert bench.score(case, bad)[0] == "fail"


def test_answer_beside_a_refused_tool_call_is_scored():
    case = next(c for c in bench.load_cases() if c["id"] == "pumps")
    refused = "a tool call failed (deny rule or tool error)"
    for reply, error, expected in (("ANSWER: 72", refused, "pass"), ("ANSWER: 71", refused, "fail"),
                                   ("", refused, "no_reply"), ("ANSWER: 72", "timeout", "no_reply")):
        with patch.object(bench, "ask", return_value={"ok": False, "response": reply, "error": error}):
            row = bench.attempt("gemini", case)
        assert row["outcome"] == expected
        assert row["error"] == error


def test_right_answer_in_prose_is_format_not_fail():
    case = next(c for c in bench.load_cases() if c["id"] == "crates")
    fence = "`" * 3
    good, bad = (f"Working...\n{fence}json\n{case[k]}\n{fence}\n" for k in ("good", "bad"))
    assert bench.score(case, good)[0] == "format"
    assert bench.score(case, bad)[0] == "fail"
    good, bad = (f"The braces balance.\n\n{case[k]}\n" for k in ("good", "bad"))
    assert bench.score(case, good)[0] == "format"
    assert bench.score(case, bad)[0] == "fail"
    assert bench.score(case, f"{case['good']}\nNo, that's wrong.")[0] == "fail"
    (summary,) = bench.summarize([dict(model="m", kind="extract", level=1, outcome="format", seconds=1)])
    assert (summary["right"], summary["n"], summary["format"]) == (1, 1, 1)


def test_median_time_leaves_out_calls_that_gave_no_reply():
    row = dict(model="m", kind="review", level=3)
    rows = [dict(row, outcome="pass", seconds=194), dict(row, outcome="fail", seconds=70),
            dict(row, outcome="no_reply", seconds=0), dict(row, outcome="no_reply", seconds=0)]
    assert next(bench.summarize(rows))["median_seconds"] == 132
    assert next(bench.summarize(rows[2:]))["median_seconds"] == 0
