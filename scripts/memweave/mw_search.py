#!/usr/bin/env python
"""Fast, read-only memory search over the memweave store.

The stable retrieval entry point for interactive use and later Phase-3 harness /
hook integration ("what did we decide before?"). Unlike index_workspace.py — which
re-scans and indexes first — this opens the existing index and searches directly
(no index(), no writes), so it's fast enough to call per-query from a hook.

Usage:
  .venv-memweave/bin/python scripts/memweave/mw_search.py "why replace mempalace" --k 5
  .venv-memweave/bin/python scripts/memweave/mw_search.py "fts5 fix" --json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

# Search hits are snippets of real transcripts — em dashes, box drawing, CJK,
# emoji. Python binds stdout to the locale encoding (cp1252 on Windows), so
# printing a hit that contains any of them raises UnicodeEncodeError and the
# search dies *after* doing all the work. CLAUDE.md routes every prior-art check
# through this script, so that failure lands in front of an agent mid-task.
# errors="replace" keeps a mangled character from killing an otherwise good result.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass  # already-wrapped or non-reconfigurable stream; not worth failing over

sys.path.insert(0, str(Path(__file__).resolve().parent))
from onnx_provider import OnnxMiniLMProvider  # noqa: E402

from memweave import MemWeave, MemoryConfig  # noqa: E402
from memweave.config import EmbeddingConfig, HybridConfig, QueryConfig, SyncConfig  # noqa: E402

DEFAULT_WORKSPACE = os.path.expanduser("~/.uncle-j-memory")
# Hybrid scoring is linear (vector_weight * vec + text_weight * bm25) and a hit missing from one channel scores 0
# there. memweave's defaults (0.7 / 0.3, min_score 0.35) cap a keyword-only hit at 0.3, under the cutoff, so a
# search for an exact phrase found nothing (recall bench 2026-12-06: memory 27.5 %). Measured on 40 exact-phrase
# probes and 15 paraphrase probes written before any run: 0.7/0.3 min .35 = 27.5 % / 46.7 %; 0.6/0.4 min .2 =
# 77.5 % / 53.3 %; 0.5/0.5 min .35 = 77.5 % / 0 % (vector-only hits fell under the cutoff). Keep the cutoff below
# both channels' weight times a typical score.
VECTOR_WEIGHT, TEXT_WEIGHT, MIN_SCORE = 0.6, 0.4, 0.2


_WAL_STATE = {"done": False, "next_try": 0.0}


def _ensure_wal_once(workspace) -> None:
    """WAL lets this reader keep reading while sync_memory.sh writes (2026-12-06, q40). Checked once per process
    once it holds; a refused switch (store busy) is retried at most once a minute. Never raises."""
    import time
    if _WAL_STATE["done"] or time.monotonic() < _WAL_STATE["next_try"]:
        return
    try:
        from mw_wal import ensure_wal
        _WAL_STATE["done"] = ensure_wal(Path(workspace) / ".memweave" / "index.sqlite") == "wal"
    except Exception as e:  # noqa: BLE001 - a search must never fail over this
        print(f"mw_wal: skipped ({type(e).__name__}: {e})", file=sys.stderr)
    if not _WAL_STATE["done"]:
        _WAL_STATE["next_try"] = time.monotonic() + 60


def _config(workspace, provider):
    return MemoryConfig(
        workspace_dir=workspace,
        embedding=EmbeddingConfig(model=provider.model),
        progress=False,
        query=QueryConfig(hybrid=HybridConfig(vector_weight=VECTOR_WEIGHT, text_weight=TEXT_WEIGHT),
                          min_score=MIN_SCORE),
        # memweave's default (sync.on_search=True) re-indexes inside search() whenever the store looks dirty at
        # open, i.e. a search became a second writer racing sync_memory.sh. Indexing is the sync's job; searches only
        # read. 2026-12-06, q40.
        sync=SyncConfig(on_search=False),
    )


_SCHEMA_TABLES = {"meta", "files", "chunks", "chunks_fts", "embedding_cache"}


def _schema_complete(workspace) -> bool:
    """Read-only: does the store already hold memweave's tables? Then a reader can skip ensure_schema()."""
    import sqlite3
    db = Path(workspace) / ".memweave" / "index.sqlite"
    if not db.is_file():
        return False
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            con.close()
    except sqlite3.Error:
        return False
    return _SCHEMA_TABLES <= names


async def _no_schema_ddl(db) -> None:  # stands in for memweave.storage.schema.ensure_schema on a read-only open
    return None


async def open_store(workspace, provider):
    """Open memweave once. Opening runs ensure_schema(), which takes SQLite's write lock, so it can collide with a
    sync even in WAL mode; searches on an open store are plain reads, which WAL never blocks. A long-lived caller
    (the MCP server) should open once and reuse. On a failed open the connection is closed here: memweave's
    __aexit__ doesn't run when __aenter__ raises, and the open aiosqlite thread would keep the process alive."""
    _ensure_wal_once(workspace)
    mem = MemWeave(_config(workspace, provider), embedding_provider=provider)
    # ensure_schema() runs CREATE ... IF NOT EXISTS through executescript, which takes the write lock even when every
    # table exists, so a reader opening during a sync waits on the writer even in WAL mode. When the schema is already
    # complete (checked read-only), skip it for this open; the indexer still runs the real one. memweave 0.2.1 imports
    # it into memweave.store, which is where it's looked up at open time.
    import memweave.store as mw_store
    real = mw_store.ensure_schema
    if _schema_complete(workspace):
        mw_store.ensure_schema = _no_schema_ddl
    try:
        await mem.__aenter__()
    except BaseException:
        await mem.close()
        raise
    finally:
        mw_store.ensure_schema = real
    return mem


async def search_store(workspace, query, *, k=5, min_score=None, provider=None, store=None):
    """Search the existing memweave index; returns a SearchResult list. Does NOT index().
    Pass `store` (from open_store) to reuse an open store, as the MCP server does; without it the store is opened and
    closed for this one search (the CLI). Pass `provider` to reuse a loaded model."""
    kwargs = {"max_results": k}
    if min_score is not None:
        kwargs["min_score"] = min_score
    if store is not None:
        return await store.search(query, **kwargs)
    mem = await open_store(workspace, provider or OnnxMiniLMProvider())
    try:
        return await mem.search(query, **kwargs)
    finally:
        await mem.close()


def _print_human(results, query):
    if not results:
        print(f"(no memory hits for {query!r})")
        return
    for r in results:
        vs = f"{r.vector_score:.3f}" if r.vector_score is not None else "—"
        ts = f"{r.text_score:.3f}" if r.text_score is not None else "—"
        print(f"[{r.score:.3f} vec={vs} bm25={ts}] {r.path}:{r.start_line}-{r.end_line}")
        print(f"  {r.snippet.strip()[:240]}")


def _print_json(results):
    print(json.dumps(
        [{"path": r.path, "score": round(r.score, 4),
          "start_line": r.start_line, "end_line": r.end_line,
          "snippet": r.snippet} for r in results],
        separators=(",", ":"), ensure_ascii=False))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("query")
    ap.add_argument("--workspace", default=DEFAULT_WORKSPACE)
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--json", action="store_true", help="emit JSON instead of human text")
    args = ap.parse_args()

    if not args.query.strip():
        print("mw_search: empty query", file=sys.stderr)
        return 2

    workspace = os.path.expanduser(args.workspace)
    index_db = Path(workspace) / ".memweave" / "index.sqlite"
    if not index_db.exists():
        print(f"mw_search: no memweave index at {index_db} — run sync_memory.sh first",
              file=sys.stderr)
        return 1

    results = asyncio.run(search_store(workspace, args.query, k=args.k, min_score=args.min_score))
    if args.json:
        _print_json(results)
    else:
        _print_human(results, args.query)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
