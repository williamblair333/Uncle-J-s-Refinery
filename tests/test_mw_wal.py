"""Exercise journal-mode changes on an isolated SQLite index."""
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts.memweave import mw_wal


@pytest.fixture
def index_db(tmp_path):
    db = tmp_path / ".memweave" / "index.sqlite"
    db.parent.mkdir()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("CREATE TABLE notes (body TEXT)")
        conn.execute("INSERT INTO notes VALUES (?)", ("saved note",))
        conn.commit()
    return db


def journal_mode(db):
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute("PRAGMA journal_mode").fetchone()[0]


def test_switch_to_wal_preserves_data_and_is_idempotent(index_db, capsys):
    assert journal_mode(index_db) == "delete"
    assert mw_wal.set_journal_mode(index_db, "wal") == "wal"
    with closing(sqlite3.connect(index_db)) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert conn.execute("SELECT body FROM notes").fetchall() == [("saved note",)]
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    capsys.readouterr()
    assert mw_wal.set_journal_mode(index_db, "wal") == "wal"
    assert capsys.readouterr().err == ""


def test_switch_back_to_delete(index_db):
    assert mw_wal.set_journal_mode(index_db, "wal") == "wal"
    assert mw_wal.set_journal_mode(index_db, "delete") == "delete"
    assert journal_mode(index_db) == "delete"


def test_missing_database_is_not_created(tmp_path):
    db = tmp_path / "missing.sqlite"
    assert mw_wal.set_journal_mode(db, "wal") == "missing"
    assert not db.exists()


def test_exclusive_writer_defers_wal_until_commit(index_db):
    with closing(sqlite3.connect(index_db)) as writer:
        writer.execute("BEGIN EXCLUSIVE")
        writer.execute("INSERT INTO notes VALUES (?)", ("another note",))
        assert mw_wal.set_journal_mode(index_db, "wal", timeout=0.1) == "deferred"
        writer.commit()
        assert mw_wal.set_journal_mode(index_db, "wal", timeout=0.1) == "wal"
    assert journal_mode(index_db) == "wal"


def test_main_checks_mode_and_undoes_wal(index_db, capsys):
    assert mw_wal.set_journal_mode(index_db, "wal") == "wal"
    assert mw_wal.main(["--db", str(index_db), "--check"]) == 0
    assert capsys.readouterr().out == "wal\n"
    assert journal_mode(index_db) == "wal"

    assert mw_wal.main(["--db", str(index_db), "--undo"]) == 0
    assert capsys.readouterr().out == "delete\n"
    assert journal_mode(index_db) == "delete"


@pytest.fixture
def mw_search(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    pytest.importorskip("memweave", exc_type=ImportError)
    monkeypatch.syspath_prepend(str(Path(mw_wal.__file__).parent))
    search = pytest.importorskip("mw_search", exc_type=ImportError)
    monkeypatch.setattr(search, "_WAL_STATE", {"done": False, "next_try": 0.0})
    monkeypatch.setitem(sys.modules, "mw_wal", mw_wal)
    return search


def test_search_enables_wal_once(mw_search, index_db, tmp_path, monkeypatch):
    ensure_wal = Mock(wraps=mw_wal.ensure_wal)
    monkeypatch.setattr(mw_wal, "ensure_wal", ensure_wal)

    mw_search._ensure_wal_once(tmp_path)
    assert journal_mode(index_db) == "wal"
    mw_search._ensure_wal_once(tmp_path)
    ensure_wal.assert_called_once_with(index_db)


def test_search_waits_sixty_seconds_after_deferral(mw_search, index_db, tmp_path, monkeypatch):
    ensure_wal = Mock(side_effect=["deferred", "wal"])
    monkeypatch.setattr(mw_wal, "ensure_wal", ensure_wal)
    clock = Mock(return_value=100.0)

    with monkeypatch.context() as patch:
        patch.setattr(time, "monotonic", clock)
        mw_search._ensure_wal_once(tmp_path)

        clock.return_value = 159.9
        mw_search._ensure_wal_once(tmp_path)
        ensure_wal.assert_called_once_with(index_db)

        clock.return_value = 160.0
        mw_search._ensure_wal_once(tmp_path)
        assert ensure_wal.call_count == 2


def _workspace_with_tables(root, tables):
    db = root / ".memweave" / "index.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as con:
        for t in tables:
            con.execute(f"CREATE TABLE {t} (x)")
        con.commit()
    return root


class _FakeMem:
    def __init__(self, fail=False):
        self.fail, self.closed, self.schema_fn_seen = fail, False, None

    async def __aenter__(self):
        import memweave.store as mw_store
        self.schema_fn_seen = mw_store.ensure_schema  # what memweave would call during this open
        if self.fail:
            raise RuntimeError("database is locked")
        return self

    async def close(self):
        self.closed = True


def _open(mw_search, monkeypatch, ws, fake):
    import asyncio
    monkeypatch.setattr(mw_search, "MemWeave", lambda *a, **k: fake)
    monkeypatch.setattr(mw_search, "_ensure_wal_once", lambda w: None)
    provider = Mock(model="m")
    return asyncio.run(mw_search.open_store(str(ws), provider))


def test_open_store_skips_schema_ddl_when_the_schema_is_complete(mw_search, tmp_path, monkeypatch):
    import memweave.store as mw_store
    real = mw_store.ensure_schema
    ws = _workspace_with_tables(tmp_path, sorted(mw_search._SCHEMA_TABLES))
    fake = _FakeMem()
    assert _open(mw_search, monkeypatch, ws, fake) is fake
    assert fake.schema_fn_seen is mw_search._no_schema_ddl  # no write lock taken by this reader
    assert mw_store.ensure_schema is real  # restored for anyone else in the process (the indexer)


def test_open_store_runs_the_real_schema_ddl_on_a_partial_schema(mw_search, tmp_path, monkeypatch):
    import memweave.store as mw_store
    real = mw_store.ensure_schema
    ws = _workspace_with_tables(tmp_path, ["meta", "files"])
    fake = _FakeMem()
    _open(mw_search, monkeypatch, ws, fake)
    assert fake.schema_fn_seen is real


def test_a_failed_open_closes_the_connection_and_restores_ensure_schema(mw_search, tmp_path, monkeypatch):
    import memweave.store as mw_store
    real = mw_store.ensure_schema
    ws = _workspace_with_tables(tmp_path, sorted(mw_search._SCHEMA_TABLES))
    fake = _FakeMem(fail=True)
    with pytest.raises(RuntimeError):
        _open(mw_search, monkeypatch, ws, fake)
    assert fake.closed  # no leaked aiosqlite thread keeping the process alive
    assert mw_store.ensure_schema is real
