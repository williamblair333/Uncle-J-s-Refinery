"""A store opened once (as the memweave MCP server does since q40) sees documents indexed after it opened, and a
search never indexes by itself. Needs memweave and the local ONNX model, so it skips elsewhere."""
import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MW = REPO / "scripts" / "memweave"
TOKEN = "zorblaxquintessentialfrobnitz"


@pytest.fixture
def mw(monkeypatch):
    pytest.importorskip("memweave", exc_type=ImportError)
    monkeypatch.syspath_prepend(str(MW))
    search = pytest.importorskip("mw_search", exc_type=ImportError)
    try:
        from onnx_provider import OnnxMiniLMProvider
        provider = OnnxMiniLMProvider()
    except Exception as e:  # noqa: BLE001 - no model on this machine
        pytest.skip(f"ONNX model unavailable: {e}")
    return search, provider


def _index(ws):
    r = subprocess.run([sys.executable, str(MW / "index_workspace.py"), "--workspace", str(ws)],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-500:]


def test_reader_config_never_indexes_on_search(mw):
    search, provider = mw
    assert search._config("/tmp/x", provider).sync.on_search is False


def test_a_long_lived_store_sees_documents_indexed_after_it_opened(mw, tmp_path):
    search, provider = mw
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "a.md").write_text("# A\n\nNotes about router firewall rules.\n")
    _index(tmp_path)

    async def go():
        store = await search.open_store(str(tmp_path), provider)
        try:
            before = await search.search_store(str(tmp_path), TOKEN, k=5, provider=provider, store=store)
            (tmp_path / "memory" / "late.md").write_text(f"# Late\n\nThe word {TOKEN} appears only here.\n")
            # Not indexed yet: with on_search off, the open store must not index it by itself.
            unindexed = await search.search_store(str(tmp_path), TOKEN, k=5, provider=provider, store=store)
            _index(tmp_path)  # a separate writer process, as sync_memory.sh is
            after = await search.search_store(str(tmp_path), TOKEN, k=5, provider=provider, store=store)
            return before, unindexed, after
        finally:
            await store.close()

    before, unindexed, after = asyncio.run(go())
    assert not any("late.md" in r.path for r in before)
    assert not any("late.md" in r.path for r in unindexed)
    assert any("late.md" in r.path for r in after)


def test_the_vector_side_of_a_long_lived_store_is_fresh_too(mw, tmp_path):
    # The token test above matches on full text. This one shares no word between query and document, so only the
    # vector side (sqlite-vec) can find it.
    search, provider = mw
    (tmp_path / "memory").mkdir()
    for i, topic in enumerate(["router firewall rules and port forwarding", "nightly backup rotation schedule"]):
        (tmp_path / "memory" / f"n{i}.md").write_text(f"# Note {i}\n\nThis note is about {topic}.\n")
    _index(tmp_path)
    query = "a cephalopod tossing citrus fruit on a coastal tower"

    async def go():
        store = await search.open_store(str(tmp_path), provider)
        try:
            (tmp_path / "memory" / "late.md").write_text(
                "# Late\n\nAn octopus juggled seven tangerines on top of the lighthouse.\n")
            _index(tmp_path)
            return await search.search_store(str(tmp_path), query, k=5, min_score=0.0, provider=provider,
                                             store=store)
        finally:
            await store.close()

    results = asyncio.run(go())
    assert results and "late.md" in results[0].path
    assert (results[0].vector_score or 0) > 0 and not results[0].text_score
