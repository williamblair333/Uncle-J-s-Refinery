"""Put the memweave store in WAL mode, best-effort (2026-12-06, q40).

In SQLite's default rollback-journal mode a writer's lock blocks every reader: while sync_memory.sh indexes (every
stack-repo Stop hook, and nightly), memory_search fails "database is locked" or stalls past its caller's deadline. In
WAL mode readers keep reading the last committed state while the one writer writes.

journal_mode=WAL is stored in the database file, so one successful switch covers every later connection, whatever
opens it. Switching needs a moment with no other connection mid-transaction, so it may be refused while a sync runs:
then this logs and returns "deferred", and the next open tries again. It never raises.

Undo: .venv-memweave/bin/python scripts/memweave/mw_wal.py --undo  (back to journal_mode=DELETE, same best-effort).
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = Path("~/.uncle-j-memory/.memweave/index.sqlite").expanduser()


def _log(msg: str) -> None:
    print(f"mw_wal: {msg}", file=sys.stderr)


def set_journal_mode(db_path: Path, mode: str = "wal", timeout: float = 1.0) -> str:
    """Returns the store's journal mode after trying: "wal"/"delete" on success, "missing", or "deferred"."""
    db_path = Path(db_path)
    if not db_path.is_file():
        return "missing"
    try:
        con = sqlite3.connect(str(db_path), timeout=timeout)
        try:
            current = con.execute("PRAGMA journal_mode").fetchone()[0].lower()
            if current == mode:
                return current
            got = con.execute(f"PRAGMA journal_mode={mode.upper()}").fetchone()[0].lower()
        finally:
            con.close()
    except sqlite3.Error as e:  # locked or busy: someone is mid-write. Leave it for the next open.
        _log(f"journal_mode={mode} deferred for {db_path}: {e}")
        return "deferred"
    if got != mode:
        _log(f"journal_mode={mode} not applied for {db_path} (still {got}); will retry on the next open")
        return "deferred"
    _log(f"{db_path} journal_mode is now {got}")
    return got


def ensure_wal(db_path: Path = DEFAULT_DB) -> str:
    return set_journal_mode(db_path, "wal")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--undo", action="store_true", help="switch back to journal_mode=DELETE")
    ap.add_argument("--check", action="store_true", help="print the current mode, change nothing")
    a = ap.parse_args(argv)
    if a.check:
        con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True, timeout=5)
        print(con.execute("PRAGMA journal_mode").fetchone()[0])
        con.close()
        return 0
    got = set_journal_mode(a.db, "delete" if a.undo else "wal")
    print(got)
    return 0 if got in ("wal", "delete") else 1


if __name__ == "__main__":
    sys.exit(main())
