"""run_index_local (scripts/lib/jdocmunch-index-local.sh) — the CLI route.

The function used to call jdocmunch's Python API and fall back to the CLI. It now
calls only the CLI, which exits 0 even when it reports {"success": false}, so the
verdict must come from the JSON. A stub CLI records its argv and prints whatever
the test asks for; nothing touches a real index.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_past_incidents import reindex_plan_lines

REPO_ROOT = Path(__file__).resolve().parents[1]
LIB = REPO_ROOT / "scripts" / "lib" / "jdocmunch-index-local.sh"

STUB = """#!/usr/bin/env bash
printf '%s\\n' "$@" > "$ARGV_FILE"
printf '%s' "$STUB_STDOUT"
exit "${STUB_RC:-0}"
"""

HARNESS = r"""
set -uo pipefail
JDOCMUNCH="$1"; PY="$2"; LOG="$3"; ROOT="$4"; LOCAL_ONLY="$5"
log() { printf '%s\n' "$*" >> "$LOG"; }
canonical_root() { printf '%s' "${1%/}"; }
is_local_only() { [[ "$LOCAL_ONLY" == 1 ]]; }
declare -A LOCAL_ONLY_IGNORE=( ["$ROOT"]=$'secret/a.md\nsecret dir/b.md' )
source "$6"
run_index_local "$ROOT" probe ${7:-}
"""


def run(tmp_path: Path, stdout: str, rc: int = 0, local_only: bool = False, rebuild: bool = False):
    stub = tmp_path / "jdocmunch-mcp"
    stub.write_text(STUB)
    stub.chmod(0o755)
    argv_file = tmp_path / "argv"
    log = tmp_path / "log"
    root = str(tmp_path / "root")
    proc = subprocess.run(
        ["bash", "-c", HARNESS, "h", str(stub), sys.executable, str(log), root,
         "1" if local_only else "0", str(LIB), *(["rebuild"] if rebuild else [])],
        env={"PATH": "/usr/bin:/bin", "ARGV_FILE": str(argv_file),
             "STUB_STDOUT": stdout, "STUB_RC": str(rc), "TMPDIR": str(tmp_path)},
        capture_output=True, text=True,
    )
    argv = argv_file.read_text().splitlines() if argv_file.exists() else []
    return proc.returncode, argv, log.read_text() if log.exists() else ""


OK = json.dumps({"success": True, "file_count": 1}, indent=2)
FAIL = json.dumps({"success": False, "error": "Folder not found: /x"}, indent=2)


def test_success_json_is_success(tmp_path):
    rc, argv, log = run(tmp_path, OK)
    assert rc == 0
    assert argv[:5] == ["index-local", "--path", str(tmp_path / "root"), "--name", "probe"]
    assert "mode: default" in log
    assert '"file_count": 1' in log  # streamed to the log


def test_success_false_with_exit_0_is_a_failure(tmp_path):
    # The real CLI does exactly this for a missing folder (verified 2026-10-23).
    rc, _, log = run(tmp_path, FAIL, rc=0)
    assert rc != 0
    assert "reported no success" in log


def test_no_json_at_all_is_a_failure(tmp_path):
    rc, _, _ = run(tmp_path, "Traceback: boom\n", rc=0)
    assert rc != 0


def test_nonzero_exit_propagates(tmp_path):
    rc, _, _ = run(tmp_path, "", rc=2)
    assert rc == 2


def test_stdout_chatter_before_json_is_tolerated(tmp_path):
    rc, _, _ = run(tmp_path, "provider says {hi}\nloading model\n" + OK)
    assert rc == 0


def test_default_repo_passes_no_posture_flags(tmp_path):
    _, argv, _ = run(tmp_path, OK)
    assert "--no-ai-summaries" not in argv
    assert "--embeddings" not in argv
    assert "--extra-ignore-pattern" not in argv


def test_local_only_repo_forces_posture_and_exclusions(tmp_path):
    rc, argv, log = run(tmp_path, OK, local_only=True)
    assert rc == 0
    assert "--no-ai-summaries" in argv
    assert argv[argv.index("--embeddings") + 1] == "off"
    pats = [argv[i + 1] for i, a in enumerate(argv) if a == "--extra-ignore-pattern"]
    # A pattern with a space must survive as one argument.
    assert pats == ["secret/a.md", "secret dir/b.md"]
    assert "mode: local-only" in log
    assert "forced exclusions: secret/a.md|secret dir/b.md" in log


def patterns(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, arg in enumerate(argv) if arg == "--extra-ignore-pattern"]


def write_ignore_file(tmp_path: Path, text: str) -> None:
    config = tmp_path / "root/config"
    config.mkdir(parents=True)
    (config / "docs-index-ignore.txt").write_text(text)


def test_the_repos_own_exclusions_are_passed_on(tmp_path):
    write_ignore_file(tmp_path, "# why\n\ncouncil/\nbench/x-*.json")  # no newline at the end
    rc, argv, log = run(tmp_path, OK)
    assert rc == 0
    assert patterns(argv) == ["council/", "bench/x-*.json"]
    assert "config/docs-index-ignore.txt" in log


def test_a_repo_without_the_file_keeps_its_stored_exclusions(tmp_path):
    _, argv, _ = run(tmp_path, OK)
    assert patterns(argv) == []


def test_a_local_only_root_uses_only_the_scripts_own_list(tmp_path):
    write_ignore_file(tmp_path, "notes/\n")
    _, argv, _ = run(tmp_path, OK, local_only=True)
    assert patterns(argv) == ["secret/a.md", "secret dir/b.md"]


def test_this_repos_list_keeps_copies_out_and_the_newest_notes_in():
    text = (REPO_ROOT / "config/docs-index-ignore.txt").read_text()
    listed = [line for line in text.splitlines() if line and not line.startswith("#")]
    for copy in ("council/", "council-pilot/", ".claude/worktrees/", "bench/recall-probes-*.json"):
        assert copy in listed
    assert not [line for line in listed if line.startswith(("changelog.d", "handoff.d"))]


def plan_for(tmp_path: Path, patterns_in_index: list[str], ignore_file: str | None) -> list[str]:
    """What the re-index script decides for a repo whose index is already at HEAD."""
    idx, src = tmp_path / "idx", tmp_path / "root"
    idx.mkdir()
    if ignore_file is not None:
        write_ignore_file(tmp_path, ignore_file)
    src.mkdir(exist_ok=True)
    git = ["git", "-C", str(src), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    (idx / "proj.json").write_text(json.dumps({
        "index_version": 3, "source_root": str(src), "head_sha": head, "corpus_shape_patterns": patterns_in_index}))
    script = (REPO_ROOT / "scripts/jdocmunch-reindex.sh").read_text(encoding="utf-8")
    return reindex_plan_lines(script, idx, src)[0]


def test_a_changed_exclusion_list_is_applied_to_an_index_at_head(tmp_path):
    decision = plan_for(tmp_path, ["old/"], "# copies\nold/\nnew/\n")
    assert decision[0] == "REINDEX" and "docs-index-ignore" in decision[3]


def test_an_applied_exclusion_list_is_left_alone(tmp_path):
    assert plan_for(tmp_path, ["b/", "a/"], "# copies\n\na/\nb/")[0] == "SKIP"


def test_an_empty_list_does_not_reindex_every_night(tmp_path):
    assert plan_for(tmp_path, ["a/"], "# nothing left out\n")[0] == "SKIP"


def test_a_repo_without_a_list_is_left_alone(tmp_path):
    assert plan_for(tmp_path, ["set-by-hand/"], None)[0] == "SKIP"


def test_a_rebuild_is_passed_on(tmp_path):
    assert "--rebuild" in run(tmp_path, OK, rebuild=True)[1]
    assert "--rebuild" not in run(tmp_path, OK)[1]


def test_a_local_only_root_is_never_rebuilt_with_embeddings(tmp_path):
    argv = run(tmp_path, OK, local_only=True, rebuild=True)[1]
    assert "--rebuild" not in argv
    assert argv[argv.index("--embeddings") + 1] == "off"


def embed_plan(tmp_path: Path, embedded: int | None, *more_args: str, stale: int = 0) -> str:
    """The decision for an unchanged index of four different sections, of which some have an embedding."""
    idx, src = tmp_path / "idx", tmp_path / "root"
    idx.mkdir()
    src.mkdir()
    (idx / "proj.json").write_text(json.dumps({
        "index_version": 3, "source_root": str(src), "indexed_at": "2999-01-01T00:00:00",
        "sections": [{"content_hash": h} for h in "abcda"]}))
    if embedded is not None:
        (idx / "proj.embeddings.jsonl").write_text("".join(
            json.dumps(row) + "\n" for row in [{"_header": True}] + [
                {"hash": f"{h}#pv1", "vector": [0.1]} for h in [*"abcd"[:embedded], *map(str, range(stale))]]))
    script = (REPO_ROOT / "scripts/jdocmunch-reindex.sh").read_text(encoding="utf-8")
    return reindex_plan_lines(script, idx, src, *more_args)[0][0]


@pytest.mark.parametrize("embedded,decision", [(None, "REBUILD"), (0, "REBUILD"), (1, "REBUILD"), (2, "SKIP"), (4, "SKIP")])
def test_a_mostly_word_only_index_is_rebuilt(tmp_path, embedded, decision):
    assert embed_plan(tmp_path, embedded, "1") == decision


def test_nothing_is_rebuilt_without_fastembed(tmp_path):
    assert embed_plan(tmp_path, None, "0") == "SKIP"


def test_a_local_only_index_is_not_rebuilt_every_night(tmp_path):
    assert embed_plan(tmp_path, None, "1", str(tmp_path / "root")) == "SKIP"


def test_embeddings_of_removed_sections_do_not_count(tmp_path):
    assert embed_plan(tmp_path, 1, "1", stale=5) == "REBUILD"


def plan_with_file(tmp_path: Path, text: str) -> list[str]:
    """The decisions for an unchanged index of one section "a", with this embeddings file."""
    idx, src = tmp_path / "idx", tmp_path / "root"
    idx.mkdir()
    src.mkdir()
    (idx / "proj.json").write_text(json.dumps({
        "index_version": 3, "source_root": str(src), "indexed_at": "2999-01-01T00:00:00",
        "sections": [{"content_hash": "a"}]}))
    (idx / "proj.embeddings.jsonl").write_text(text)
    script = (REPO_ROOT / "scripts/jdocmunch-reindex.sh").read_text(encoding="utf-8")
    return [line[0] for line in reindex_plan_lines(script, idx, src, "1")]


@pytest.mark.parametrize("line", ['{"hash":"a#pv1","vector":[1]}', '{"vector": [1], "hash": "a#pv1"}', '  {"hash" : "a"}'])
def test_other_ways_to_write_the_same_line_are_read(tmp_path, line):
    assert plan_with_file(tmp_path, '{"_header": true}\n' + line + "\n") == ["SKIP"]


def test_an_unreadable_embeddings_file_warns_and_is_not_rebuilt_every_night(tmp_path):
    assert plan_with_file(tmp_path, '{"_header": true}\n{"key": "a", "vector": [1]}\n') == ["WARN", "SKIP"]


def test_a_file_with_only_a_header_is_word_only(tmp_path):
    assert plan_with_file(tmp_path, '{"_header": true}\n') == ["REBUILD"]


def run_script(tmp_path: Path, fastembed: bool = True, model_works: bool = True, old_file: str = "",
               local_only: str = "") -> tuple[list[str], str]:
    """The whole script on two word-only indexes, with a stub indexer and a stand-in for fastembed.

    Returns the indexer's calls and the script's output."""
    home, root = tmp_path / "home", tmp_path / "stack"
    idx = home / ".doc-index" / "local"
    idx.mkdir(parents=True, exist_ok=True)
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / "scripts" / "lib").mkdir(parents=True)
    (tmp_path / "lib").mkdir()
    # -S keeps out the packages of the python that runs the tests, which may have the real one.
    if fastembed:
        (tmp_path / "lib" / "fastembed.py").write_text("")
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        (idx / f"{name}.json").write_text(json.dumps({
            "index_version": 3, "source_root": str(tmp_path / name), "indexed_at": "2999-01-01T00:00:00",
            "sections": [{"content_hash": "a"}]}))
        if old_file:
            (idx / f"{name}.embeddings.jsonl").write_text(old_file)
    script = (REPO_ROOT / "scripts/jdocmunch-reindex.sh").read_text(encoding="utf-8")
    real_root = "LOCAL_ONLY_ROOTS=(\n    /opt/proj/jaredrhod/vaults/brain\n"
    assert script.count(real_root) == 1
    script = script.replace(real_root, f"LOCAL_ONLY_ROOTS=(\n    {tmp_path / (local_only or 'none')}\n")
    (root / "scripts" / "jdocmunch-reindex.sh").write_text(script, encoding="utf-8")
    (root / "scripts" / "lib" / LIB.name).write_text(LIB.read_text(encoding="utf-8"), encoding="utf-8")
    python = root / ".venv" / "bin" / "python"
    python.write_text(f'#!/bin/sh\nPYTHONPATH={tmp_path}/lib exec {sys.executable} -S "$@"\n')
    stub = root / ".venv" / "bin" / "jdocmunch-mcp"
    stub.write_text('#!/bin/sh\necho "$@" >> "$CALLS"\n'
                    'if [ "$MODEL_WORKS" = 1 ]; then echo x > "$HOME/.doc-index/local/$5.embeddings.jsonl"; fi\n'
                    'echo \'{"success": true}\'\n')
    python.chmod(0o755)
    stub.chmod(0o755)
    calls = tmp_path / "calls"
    done = subprocess.run(["bash", str(root / "scripts" / "jdocmunch-reindex.sh")], capture_output=True, text=True, timeout=60, env={
        "PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(tmp_path), "CALLS": str(calls),
        "MODEL_WORKS": "1" if model_works else "0"})
    assert done.returncode == 0, done.stdout + done.stderr
    assert not list(tmp_path.glob("jdoc-*"))
    return calls.read_text().splitlines() if calls.exists() else [], done.stdout


@pytest.mark.parametrize("old_file", ["", '{"_header": true}\n'])
@pytest.mark.parametrize("model_works", [True, False])
def test_rebuilds_stop_when_the_first_one_gets_no_embeddings(tmp_path, model_works, old_file):
    calls, out = run_script(tmp_path, model_works=model_works, old_file=old_file)
    assert ["--rebuild" in call for call in calls] == [True, model_works]
    assert ("without embeddings" in out) is not model_works


def test_the_script_rebuilds_nothing_without_fastembed(tmp_path):
    assert run_script(tmp_path, fastembed=False)[0] == []


def test_the_script_leaves_its_local_only_roots_alone(tmp_path):
    calls, _ = run_script(tmp_path, local_only="one")
    assert len(calls) == 1 and "--name two" in calls[0]


def test_the_log_says_why_an_index_was_not_rebuilt(tmp_path):
    calls, out = run_script(tmp_path, old_file='{"_header": true}\n{"key": "a"}\n')
    assert calls == []
    assert out.count("can't read its embeddings file") == 2


def test_the_log_says_why_a_manifest_was_skipped(tmp_path):
    (tmp_path / "home" / ".doc-index" / "local").mkdir(parents=True)
    (tmp_path / "home" / ".doc-index" / "local" / "torn.json").write_text("{")
    assert "torn — manifest unreadable" in run_script(tmp_path, fastembed=False)[1]
