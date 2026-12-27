from functools import partial
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import recall_bench as bench
from recall_bench_lib import hit_at_k, phrase_is_clean, recall


@pytest.mark.parametrize("phrase", [
    "distinctive retrieval scores expose indexing drift",
    "capture worker output before stopping",
    "distinctive retrieval score threshold",
])
def test_clean_phrase(phrase):
    assert phrase_is_clean(phrase)


@pytest.mark.parametrize("phrase", [
    "only three words",
    "one two three four five six seven eight nine ten",
    "find deadbeef inside this payload",
    "find 550e8400-e29b-41d4-a716-446655440000 inside this payload",
    "token counter 2026 1337 32",
    "record Work work before stopping",
    "the and or but with index",
    "…distinct results expose indexing defects",
    "distinct results expose indexing def…",
    "the distinctive retrieval score",      # starts on a stopword: a fragment (2026-12-05)
    "tokens column and its",                 # ends on a stopword
    "6 heretic on llama server",             # starts with a digit
])
def test_dirty_phrase(phrase):
    assert not phrase_is_clean(phrase)


def test_scoring():
    ranked = ["a", "b", "c", "d", "sibling", "original"]
    assert hit_at_k(iter(ranked), {"original", "sibling"})
    assert not hit_at_k(ranked, {"original"})
    assert not hit_at_k(ranked, {"sibling"}, k=4)
    assert not hit_at_k([], {"a"})
    assert recall(3, 5) == 0.6
    assert recall(0, 0) == 0.0


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def add(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "--", name], cwd=root, check=True)


def test_seed_code_uses_prose_and_all_tracked_siblings(repo):
    add(repo, "scripts/a.py", '"""Hermetic retrieval preserves reproducible scores."""\n'
        '# Repeated indexing boilerplate appears everywhere\n')
    add(repo, "scripts/nested/b.py", 'x = "HERMETIC retrieval preserves reproducible scores"\n'
        '# Repeated indexing boilerplate appears everywhere\n')
    for name in ("c", "d"):
        add(repo, f"scripts/{name}.py",
            '# Repeated indexing boilerplate appears everywhere\n')
    add(repo, "scripts/e.py", 'x = "Ordinary string literals supply no candidates"\n')
    (repo / "scripts/untracked.py").write_text(
        "# Hermetic retrieval preserves reproducible scores")
    args = ["seed", "--target", "code", "--n", "25", "--seed", "7"]
    assert bench.main(args, root=repo) == 0
    path = bench.probe_path(repo, "code")
    initial = path.read_bytes()
    assert bench.main(args, root=repo) == 0
    assert path.read_bytes() == initial
    assert json.loads(initial) == [{
        "id": "code-001",
        "phrase": "hermetic retrieval preserves reproducible scores",
        "expect": ["scripts/a.py", "scripts/nested/b.py"],
    }]


def test_seed_docs_only_uses_tracked_docs_and_top_level_markdown(repo):
    phrase = "Hermetic retrieval preserves reproducible scores"
    add(repo, "README.md", phrase)
    add(repo, "docs/nested/guide.md", phrase)
    add(repo, "other/ignore.md", phrase)
    assert bench.main(["seed", "--target", "docs"], root=repo) == 0
    [probe] = json.loads(bench.probe_path(repo, "docs").read_text())
    assert probe["expect"] == ["README.md", "docs/nested/guide.md"]


def test_memory_seed_is_deterministic_and_private(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for index in range(4):
        (corpus / f"common-{index}.md").write_text(
            "Repeated indexing boilerplate appears everywhere")
    (corpus / "one.md").write_text("Hermetic retrieval preserves reproducible scores")
    (corpus / "two.md").write_text("HERMETIC retrieval preserves reproducible scores")
    args = ["seed", "--target", "memory", "--corpus", str(corpus), "--seed", "7"]
    with pytest.raises(SystemExit, match="2"):
        bench.main([*args, "--output", str(repo / "private.json")], root=repo)
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    with pytest.raises(SystemExit, match="2"):
        bench.main([*args, "--output", str(alias / "private.json")], root=repo)
    assert not (repo / "private.json").exists()
    assert bench.main(args, root=repo) == 0
    path = bench.probe_path(repo, "memory")
    initial = path.read_bytes()
    assert bench.main(args, root=repo) == 0
    assert path.read_bytes() == initial
    [probe] = json.loads(initial)
    assert probe["expect"] == ["one.md", "two.md"]
    assert "boilerplate" not in initial.decode()


@pytest.mark.parametrize(("score", "expected"), [(0.69, 1), (0.70, 0), (0.71, 0)])
def test_regression(score, expected, capsys):
    assert bench.compare_baseline({"code": {"recall": score}},
                                  {"code": {"recall": 0.80}}) == expected
    assert ("REGRESSION" in capsys.readouterr().out) == bool(expected)


def test_missing_baseline(repo, capsys):
    assert bench.main(["run", "--target", "code"], root=repo) == 2
    assert "--update-baseline" in capsys.readouterr().out


@pytest.mark.parametrize("previous,current,options,rc,summary", [
    ({"code": .80, "memory_paraphrase": .60}, {"code": .74, "memory_paraphrase": .54},
     [], 3, "code 80.00% → 74.00%, memory-paraphrase 60.00% → 54.00%"),
    ({"code": .80}, {"code": .75}, [], 0, "no regression"),
    ({"code": .80}, {"code": .74}, ["--max-drop", "0.06"], 0, "no regression"),
    (None, {"code": .74}, [], 0, "no baseline"),
])
def test_compare_history(repo, capsys, previous, current, options, rc, summary):
    history = repo / "state/recall-history.jsonl"
    history.parent.mkdir(exist_ok=True)
    entries = [entry for entry in (previous, current) if entry is not None]
    history.write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    assert bench.main(["compare", *options], root=repo) == rc
    output = capsys.readouterr().out.splitlines()
    assert len(output) == 1
    assert summary in output[0]


@pytest.mark.parametrize("previous,current,rc", [
    (.74, .70, 3),
    (.75, .72, 0),
    (None, .70, 3),
])
def test_compare_pinned_baseline_drift(repo, capsys, previous, current, rc):
    history = repo / bench.HISTORY_PATH
    history.parent.mkdir(exist_ok=True)
    history.write_text("".join(
        json.dumps({"code": score}) + "\n" for score in (previous, current) if score is not None
    ))
    bench.write_json(repo / "bench/recall-baseline.json", {"code": {"recall": .82}})

    assert bench.main(["compare"], root=repo) == rc
    output = capsys.readouterr().out.splitlines()
    assert len(output) == 1
    if rc == 3:
        assert "below baseline" in output[0]
        assert "code 82.00% → 70.00%" in output[0]


LOCKED_PAYLOAD = {"error": "search_failed", "detail": "database is locked"}


def test_tool_call_retries_locked_search(monkeypatch):
    monkeypatch.setitem(bench.LOCK_RETRIES, "count", 0)
    payload = {"results": [{"path": "one.md"}]}
    client = Mock()
    client.request.side_effect = [
        {"structuredContent": LOCKED_PAYLOAD},
        {"structuredContent": payload},
    ]

    assert bench.tool_call(client, "memory_search", {"query": "q"}, sleeps=(0, 0, 0)) == payload
    assert client.request.call_count == 2
    assert bench.LOCK_RETRIES["count"] == 1


def test_tool_call_counts_server_retries(monkeypatch):
    monkeypatch.setitem(bench.LOCK_RETRIES, "count", 0)
    payload = {"results": [], "retries": 3}
    client = Mock()
    client.request.return_value = {"structuredContent": payload}

    assert bench.tool_call(client, "memory_search", {"query": "q"}, sleeps=(0, 0, 0)) == payload
    assert client.request.call_count == 1
    assert bench.LOCK_RETRIES["count"] == 3


def test_tool_call_raises_when_lock_retries_are_exhausted(monkeypatch):
    monkeypatch.setitem(bench.LOCK_RETRIES, "count", 0)
    client = Mock()
    client.request.return_value = {"structuredContent": LOCKED_PAYLOAD}
    sleeps = (0, 0, 0)

    with pytest.raises(ValueError, match="memory_search returned a search or index error"):
        bench.tool_call(client, "memory_search", {"query": "q"}, sleeps=sleeps)
    assert client.request.call_count == len(sleeps) + 1
    assert bench.LOCK_RETRIES["count"] == len(sleeps)


@pytest.fixture
def fake_server(tmp_path):
    script = tmp_path / "fake_mcp.py"
    script.write_text("""
import json
import os
from pathlib import Path
import sys

search, resolver, field = sys.argv[1:]
index_root = Path(os.environ.get("FAKE_MCP_INDEX_ROOT", Path.cwd()))
initialized = False
lock_first_search = os.environ.get("FAKE_MCP_LOCK_FIRST_SEARCH") == "1"
for line in sys.stdin:
    message = json.loads(line)
    method = message["method"]
    if method == "notifications/initialized":
        initialized = True
        continue
    if method == "initialize":
        result = {}
    elif method == "tools/list":
        assert initialized
        result = {"tools": [{"name": search, "inputSchema": {
            "type": "object", "properties": {"query": {"type": "string"}},
        }}]}
    else:
        assert method == "tools/call"
        name = message["params"]["name"]
        args = message["params"]["arguments"]
        if name == resolver:
            payload = {"repo": "local/fixture", "indexed": args["path"] == str(index_root)}
        elif resolver != "None" and "repo" not in args:
            payload = {"error": "Input validation error: 'repo' is a required property"}
        else:
            assert name == search
            if resolver == "None":
                assert args["k"] == 5
                hit = "elsewhere/one.md"
            else:
                assert args["max_results"] == 5
                assert args["repo"] == "local/fixture"
                hit = str(index_root / "nested" / "one.md")
            rows = [{field: "wrong"}] * 4 + [{field: hit}]
            payload = {"results": rows if args["query"].startswith("Hit") else []}
        if search == "memory_search":
            if lock_first_search:
                payload = {"error": "search_failed", "detail": "database is locked"}
                lock_first_search = False
            result = {"structuredContent": payload}
        else:
            result = {"content": [{"type": "text", "text": json.dumps(payload)}],
                      "isError": "error" in payload}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
""", encoding="utf-8")
    return {
        server: [sys.executable, str(script), search, str(resolver), field]
        for server, search, resolver, field in bench.TARGETS.values()
    }


def test_memory_targets_recover_from_lock_back_to_back(repo, monkeypatch, fake_server):
    monkeypatch.setenv("FAKE_MCP_LOCK_FIRST_SEARCH", "1")
    monkeypatch.setitem(bench.LOCK_RETRIES, "count", 0)
    monkeypatch.setattr(bench, "tool_call", partial(bench.tool_call, sleeps=(0, 0, 0)))

    for retry_count, target in enumerate(("memory", "memory-paraphrase"), start=1):
        probes = [{"id": "memory-001", "phrase": f"Hit the {target} phrase", "expect": ["one.md"]}]
        assert bench.score_target(repo, target, probes, 5, fake_server) == []
        assert bench.LOCK_RETRIES["count"] == retry_count


def test_run_with_compact_schemas(repo, tmp_path, monkeypatch, fake_server, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    def prefix(target):  # a paraphrase track uses the ids of its base track
        return target.removesuffix("-paraphrase")

    for target in bench.TARGETS:
        expected = "one.md" if target.startswith("memory") else "nested/one.md"
        bench.write_json(bench.probe_path(repo, target), [
            {"id": f"{prefix(target)}-001", "phrase": "Hit the private phrase", "expect": [expected]},
            {"id": f"{prefix(target)}-002", "phrase": "Miss the private phrase", "expect": [expected]},
        ])

    assert bench.main(["run", "--update-baseline"], root=repo, commands=fake_server) == 0
    output = capsys.readouterr().out
    baseline_path = repo / "bench/recall-baseline.json"
    baseline = json.loads(baseline_path.read_text())
    for target in bench.TARGETS:
        assert f"{target}: probes=2 hits=1 recall@5=50.00%" in output
        assert f"{target}: missed IDs: {prefix(target)}-002" in output
        assert set(baseline[target]) == {"recall", "probes", "date"}
        assert baseline[target]["recall"] == 0.5
    assert "private phrase" not in output + baseline_path.read_text()
    assert bench.main(["run", "--record-history"], root=repo, commands=fake_server) == 0
    assert not (repo / "bench/recall-history.jsonl").exists()
    entry = json.loads((repo / "state/recall-history.jsonl").read_text())
    assert f"history: recorded {entry['date']}" in capsys.readouterr().out.splitlines()
    assert {key: entry[key] for key in ("code", "docs", "docs_paraphrase", "memory", "memory_paraphrase")} == {
        "code": .5, "docs": .5, "docs_paraphrase": .5, "memory": .5, "memory_paraphrase": .5,
    }
    assert "private phrase" not in json.dumps(entry)


def test_run_uses_main_checkout_index_from_linked_worktree(
    repo, tmp_path, monkeypatch, fake_server, capsys,
):
    subprocess.run([
        "git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com",
        "commit", "--quiet", "--allow-empty", "-m", "Initialize fixture",
    ], cwd=repo, check=True)
    worktree = tmp_path / "linked"
    subprocess.run(["git", "worktree", "add", "--quiet", "--detach", str(worktree)],
                   cwd=repo, check=True)
    monkeypatch.setenv("FAKE_MCP_INDEX_ROOT", str(repo))
    bench.write_json(bench.probe_path(worktree, "code"), [
        {"id": "code-001", "phrase": "Hit the fixture phrase", "expect": ["nested/one.md"]},
    ])
    args = ["run", "--target", "code", "--update-baseline"]

    assert bench.main(args, root=worktree, commands=fake_server) == 0
    assert "recall@5=100.00%" in capsys.readouterr().out

    explicit_root = tmp_path / "other-checkout"
    explicit_root.mkdir()
    assert bench.main([*args, "--index-root", str(explicit_root)],
                      root=worktree, commands=fake_server) == 2
    assert f"{explicit_root} is not indexed" in capsys.readouterr().err

    monkeypatch.setenv("FAKE_MCP_INDEX_ROOT", str(explicit_root))
    assert bench.main([*args, "--index-root", str(explicit_root)],
                      root=worktree, commands=fake_server) == 0
    assert "recall@5=100.00%" in capsys.readouterr().out


@pytest.mark.parametrize("target", ["docs", "docs-paraphrase"])
def test_every_expected_doc_exists(target):
    """A renamed page would make its question impossible to hit, and the score would drop without a reason."""
    probes = json.loads(bench.probe_path(bench.ROOT, target).read_text())
    assert probes and len({probe["id"] for probe in probes}) == len(probes)
    assert [path for probe in probes for path in probe["expect"] if not (bench.ROOT / path).is_file()] == []


@pytest.mark.parametrize("target", ["docs-paraphrase", "memory-paraphrase"])
def test_paraphrase_tracks_cannot_be_seeded_over(repo, target):
    with pytest.raises(SystemExit):
        bench.main(["seed", "--target", target], root=repo)


def _memory_run(repo, home, monkeypatch, commands, names, kept):
    monkeypatch.setenv("HOME", str(home))
    store = home / ".uncle-j-memory/memory"
    store.mkdir(parents=True)
    for name in kept:
        (store / name).write_text("x")
    bench.write_json(bench.probe_path(repo, "memory"), [
        {"id": f"memory-{i:03}", "phrase": "Hit the private phrase" if name == "one.md" else "Miss the private phrase",
         "expect": [name]} for i, name in enumerate(names, 1)])
    return bench.main(["run", "--target", "memory", "--update-baseline"], root=repo, commands=commands)


def test_a_probe_whose_file_left_the_store_is_left_out_and_named(repo, tmp_path, monkeypatch, fake_server, capsys):
    names = ["one.md", "two.md", "three.md", "private-session.md"]
    assert _memory_run(repo, tmp_path / "home", monkeypatch, fake_server, names, names[:3]) == 0
    out = capsys.readouterr().out
    assert "memory: probes=3 hits=1 recall@5=33.33%" in out
    assert "memory: missed IDs: memory-002, memory-003\n" in out
    assert "memory: left out, file no longer in the store: memory-004" in out
    assert "private" not in out


def test_many_files_gone_is_a_failure_not_a_better_score(repo, tmp_path, monkeypatch, fake_server, capsys):
    names = ["one.md", "two.md", "three.md", "four.md"]
    assert _memory_run(repo, tmp_path / "home", monkeypatch, fake_server, names, names[:2]) == 2
    captured = capsys.readouterr()
    assert "2 of 4 probes point at files that left the memory store" in captured.err
    assert "recall@5" not in captured.out


def test_no_store_leaves_nothing_out(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    probes = [{"id": "memory-001", "phrase": "x", "expect": ["one.md"]}]
    assert bench.split_gone("memory", probes) == (probes, [])
