"""The installed code and doc indexers still behave, checked on a throwaway repo.

They upgrade themselves at night, so two past incidents (bench/incident-controls.md) could come back
without a line changing here. CI has neither server and skips this file.
"""
import json
import os
import selectors
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from offline_smoke import MCPClient  # noqa: E402


def _server(name):
    """The server in this checkout's .venv, or in the main checkout's when this is a worktree."""
    git = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                         cwd=REPO, capture_output=True, text=True)
    for root in (REPO, Path(git.stdout.strip() or REPO).parent):
        path = root / ".venv/bin" / name
        if path.is_file():
            return str(path)
    pytest.skip(f"{name} is not installed here")


def _env(home):
    home.mkdir()
    return {"PATH": os.environ["PATH"], "HOME": str(home),
            "CODE_INDEX_PATH": str(home / "code"), "DOC_INDEX_PATH": str(home / "docs")}


def _call(client, tool, **arguments):
    result = client.request("tools/call", {"name": tool, "arguments": arguments})
    assert not result.get("isError"), result
    return result["content"][0]["text"]


def test_compact_graph_keeps_its_edges(tmp_path):
    """2026-12-03: the compact answer left every edge out and still looked complete."""
    server, env, repo = _server("jcodemunch-mcp"), _env(tmp_path / "home"), tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("from core import f\n\ndef g():\n    return f()\n")
    (repo / "core.py").write_text("from leaf import k\n\ndef f():\n    return k()\n")
    (repo / "leaf.py").write_text("def k():\n    return 1\n")
    with (tmp_path / "stderr").open("w") as err, selectors.DefaultSelector() as selector, \
            subprocess.Popen([server], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=err, env=env, cwd=repo) as process:
        try:
            client = MCPClient(process, selector, time.monotonic() + 60)
            client.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                          "clientInfo": {"name": "test", "version": "0"}})
            client.send("notifications/initialized")
            name = json.loads(_call(client, "index_folder", path=str(repo), use_ai_summaries=False))["repo"]
            compact = _call(client, "get_dependency_graph", repo=name, file="core.py",
                            direction="both", format="compact")
        finally:
            process.kill()
    assert compact.startswith("#MUNCH/"), compact
    assert "\np,core.py,leaf.py\n" in compact
    assert "\np,core.py,app.py\n" in compact


def test_doc_index_leaves_ignored_and_dot_folders_out(tmp_path):
    """2026-07-30: ignored dot folders leaked in, and 104 documents became 357."""
    server, env, repo = _server("jdocmunch-mcp"), _env(tmp_path / "home"), tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".gitignore").write_text(".venv-memweave/\n.pytest_cache/\nbuilt/\n")
    for folder in ("docs", "built", ".venv-memweave", ".pytest_cache", ".git"):
        (repo / folder).mkdir(exist_ok=True)
        (repo / folder / "notes.md").write_text(f"# Notes in {folder}\n\ntext\n")
    done = subprocess.run([server, "index-local", "--path", str(repo), "--name", "fixture",
                           "--no-ai-summaries", "--no-embeddings"],
                          env=env, cwd=repo, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["files"] == ["docs/notes.md"]
