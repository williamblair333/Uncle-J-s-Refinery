# Upstream note for memweave: open the store in WAL mode

Draft for the memweave fork (`/opt/proj/forks/memweave`); not filed upstream. 2026-12-06.

## What happens

`memweave/store.py` opens the index with `aiosqlite.connect(str(db_path))` and sets no PRAGMAs, so SQLite uses its
default rollback-journal mode. In that mode one writer locks out every reader. A process that indexes (`MemWeave.index()`)
while another searches makes the search fail with `sqlite3.OperationalError: database is locked`, or wait on SQLite's
5 s busy timeout once per operation, which stacks across the several queries a hybrid search runs. The writer
sees the same thing from its side (`StorageError ... database is locked` in `get_file`).

It shows up whenever a long-lived reader (an MCP server) and a periodic indexer share one store: we measured searches
failing about 6 s into a sweep whenever a sync overlapped, and the indexer's log holds 13 lock errors since 2026-06-14.

Every open also runs `ensure_schema()` (idempotent DDL), which takes a write lock briefly even when nothing changes,
so two readers opening at once can collide too.

## Suggested fix

After connecting, before `ensure_schema()`:

```python
await self._db.execute("PRAGMA journal_mode=WAL")
await self._db.execute("PRAGMA busy_timeout=5000")
```

WAL lets readers see the last committed state while one writer writes, and it's stored in the file, so one switch
covers every later connection. Caveats to document: a plain file copy of `index.sqlite` misses pages still in `-wal`
(back up with `sqlite3 .backup` or after `PRAGMA wal_checkpoint(TRUNCATE)`), and WAL needs all processes on one host,
not a network filesystem.

Optional: skip `ensure_schema()`'s DDL when the schema version already matches, so read-only opens never need a
write lock.

## What we did meanwhile (Uncle J's Refinery, q40)

`scripts/memweave/mw_wal.py` switches the store to WAL from our own open paths (the indexer and the search path),
best-effort; `memory_search` and the recall bench retry a locked search a bounded number of times and count it.
