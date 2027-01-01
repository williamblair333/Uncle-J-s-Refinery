"""The agent docs' claims about the munch tools, checked against the installed packages (scripts/tool_claims.py)."""

import importlib.util
from pathlib import Path
import re
import subprocess
import sys

import pytest

from scripts import tool_claims

ROOT = Path(__file__).resolve().parents[1]
TOOLS = {"search_ast": {"category", "repo"}, "get_churn_rate": {"repo"}}
WORDS = {"git_history", "repo"}
SCHEMAS = {"pkg": {"search_ast": {"properties": {"limit": {"default": 20}, "repo": {}}, "required": ["repo"]}}}
FACT = {"id": "x", "doc": "D.md", "says": "limit is 20", "package": "pkg"}


def doc(text):
    return tool_claims.check_doc("D.md", text, TOOLS, WORDS)


def fact(source="", text="The limit\n  is 20.", **extra):
    return tool_claims.check_fact({**FACT, **extra}, {"D.md": text}, SCHEMAS, lambda package, name: source)


@pytest.mark.skipif(any(importlib.util.find_spec(p) is None for p in tool_claims.SERVERS.values()),
                    reason="the munch packages aren't installed for this interpreter")
def test_every_claim_in_the_docs_holds_for_the_installed_packages():
    run = subprocess.run([sys.executable, str(ROOT / "scripts" / "tool_claims.py")], capture_output=True, text=True,
                         timeout=240)
    assert run.returncode == 0, run.stdout + run.stderr


def test_the_facts_file_is_sound_without_the_packages():
    """The part a machine without the munch packages can check: the test above skips there."""
    facts = tool_claims.load_facts(ROOT / tool_claims.FACTS)
    docs = {name: (ROOT / name).read_text(encoding="utf-8") for name in {f["doc"] for f in facts}}
    sentence_only = ("id", "doc", "says", "package")
    problems = [p for f in facts for p in tool_claims.check_fact({k: f[k] for k in sentence_only}, docs, {}, None)]
    assert facts and problems == []
    assert {f["package"] for f in facts} <= {*tool_claims.SERVERS.values(), tool_claims.REPO}
    for pattern in (p for f in facts for p in (*f.get("code", []), *f.get("not_code", []))):
        re.compile(pattern, re.MULTILINE)


def test_a_parameter_the_tool_does_not_take_is_reported():
    assert doc('Run `search_ast(category="security")`, `search_ast(format="auto")` or `print(x=1)`.') == []
    assert doc('`search_ast(category=("a"), kind=1)`') == ["D.md:1 call search_ast has no parameter kind"]
    assert doc('\nRun `search_ast(kind="security")`.') == ["D.md:2 call search_ast has no parameter kind"]


def test_a_name_that_left_the_code_is_reported_but_a_path_is_not():
    assert doc("`git_history`, `search_ast`, `scripts/no_such.py`, `no_such.py`, `~/no_such/x`, plain no_such") == []
    assert doc("Read `auto_compacted: true`.") == ["D.md:1 name auto_compacted is not in the installed code"]


def test_a_name_only_in_a_comment_or_docstring_does_not_count():
    words = tool_claims.code_words(
        'def f(an_arg):\n    """old_key is gone."""\n    # older_key too\n    return {"new_key": a.an_attr, "says a_word": 1}\n')
    assert {"f", "an_arg", "new_key", "an_attr", "a_word"} <= words
    assert not {"old_key", "older_key"} & words


def test_a_schema_fact():
    assert fact(tool="search_ast", param="limit", default=20) == []
    assert fact(tool="search_ast", param="repo", required=True) == []
    assert "is 20, the doc says 30" in fact(tool="search_ast", param="limit", default=30)[0]
    assert "is not required" in fact(tool="search_ast", param="limit", required=True)[0]
    assert "has no parameter depth" in fact(tool="search_ast", param="depth")[0]
    assert "has no tool gone" in fact(tool="gone", param="limit")[0]


def test_a_code_fact():
    assert fact("CAP = 20\n", file="m.py", code=["^CAP = 20$"], not_code=["OLD"]) == []
    assert "no longer has" in fact("CAP = 30\n", file="m.py", code=["^CAP = 20$"])[0]
    assert "now has" in fact("OLD\n", file="m.py", not_code=["OLD"])[0]
    assert "is gone" in fact(None, file="m.py", code=["CAP"])[0]


def test_a_fact_whose_sentence_left_the_doc_is_reported():
    assert "no longer says" in fact("CAP = 20", text="The limit is 30.", file="m.py", code=["CAP"])[0]


@pytest.mark.parametrize("entry, reason", [
    ('id="a"\ndoc="D"\npackage="p"\ntool="t"\nparam="q"', "lacks"),
    ('id="a"\ndoc="D"\npackage="p"\nsays="s"', "checks nothing"),
    ('id="a"\ndoc="D"\npackage="p"\nsays="s"\nfile="f"\ncode=[]', "checks nothing"),
    ('id="a"\ndoc="D"\npackage="p"\nsays="s"\ntool="t"\nparam="q"\n[[fact]]\n'
     'id="a"\ndoc="D"\npackage="p"\nsays="s"\ntool="t"\nparam="q"', "twice"),
])
def test_an_entry_that_checks_nothing_is_refused(tmp_path, entry, reason):
    path = tmp_path / "facts.toml"
    path.write_text("[[fact]]\n" + entry)
    with pytest.raises(ValueError, match=reason):
        tool_claims.load_facts(path)


def test_a_wrong_claim_is_printed_and_fails_the_run(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["tool_claims.py"])
    monkeypatch.setattr(tool_claims, "check", lambda root: ["D.md:1 wrong"])
    assert tool_claims.main() == 1
    assert "D.md:1 wrong" in capsys.readouterr().out


def test_a_missing_package_or_server_is_not_a_pass(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys, "argv", ["tool_claims.py"])
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python"))
    assert tool_claims.main() == 2
    assert "could not check" in capsys.readouterr().err
    with pytest.raises(tool_claims.CannotCheck):
        tool_claims.package_dir("no_such_package_here")


@pytest.mark.parametrize("error", [FileNotFoundError("CLAUDE.md"), ValueError("bad TOML")])
def test_unreadable_input_is_not_a_pass_or_a_wrong_claim(monkeypatch, capsys, error):
    def fail(root):
        raise error

    monkeypatch.setattr(sys, "argv", ["tool_claims.py"])
    monkeypatch.setattr(tool_claims, "check", fail)
    assert tool_claims.main() == 2
    assert str(error) in capsys.readouterr().err


def test_a_server_that_fails_is_not_a_pass(monkeypatch):
    async def broken(command, env):
        raise RuntimeError("boom")

    async def empty(command, env):
        return {}

    monkeypatch.setattr(tool_claims, "SERVERS", {Path(sys.executable).name: "pkg"})
    for listing, reason in ((broken, "boom"), (empty, "listed no tools")):
        monkeypatch.setattr(tool_claims, "_list_tools", listing)
        with pytest.raises(tool_claims.CannotCheck, match=reason):
            tool_claims.live_schemas()


OWN = [f for f in tool_claims.load_facts(ROOT / tool_claims.FACTS) if f["package"] == tool_claims.REPO]


@pytest.mark.parametrize("own", OWN, ids=lambda f: f["id"])
def test_what_the_docs_say_about_our_own_scripts_holds(own):
    # Needs no munch package, so a machine without them checks these too.
    docs = {own["doc"]: (ROOT / own["doc"]).read_text(encoding="utf-8")}
    assert tool_claims.check_fact(own, docs, {}, tool_claims.read_installed) == []
    assert tool_claims.check_fact(own, docs, {}, lambda package, name: "") != []


def test_a_repo_file_that_is_gone_is_reported():
    gone = {**FACT, "package": tool_claims.REPO, "file": "scripts/no_such_file.py", "code": ["x"]}
    assert "is gone" in tool_claims.check_fact(gone, {"D.md": "limit is 20"}, {}, tool_claims.read_installed)[0]


def test_every_failure_name_in_the_readme_table_is_one_healthcheck_reports():
    table = (ROOT / "README.md").read_text(encoding="utf-8").split("| Banner says | Fix |", 1)[1].split("\n\n", 1)[0]
    first_cells = [row.split("|")[1] for row in table.splitlines()[2:]]
    names = [name.split("(")[0] for cell in first_cells for name in re.findall(r"`([^`]+)`", cell)]
    source = (ROOT / "healthcheck.sh").read_text(encoding="utf-8")
    reported = {name.split("(")[0] for name in re.findall(r'^\s*record_fail "([^"]+)"', source, re.MULTILINE)}
    assert len(names) > 8
    assert [name for name in names if name not in reported] == []
