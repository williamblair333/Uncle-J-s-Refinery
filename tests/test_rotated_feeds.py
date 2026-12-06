"""The jsonl feeds' readers see a feed's rotation archives as well as its live file (STANDARDS state-rotation).

Archives are made with scripts/rotate_state.py's own copytruncate and naming, so a reader and the rotator can't
drift apart.
"""
import gzip
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import offload_report  # noqa: E402
import qf_rate_limits  # noqa: E402
import qf_weekly_digest as digest  # noqa: E402
import rotate_state  # noqa: E402


def _rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def _rotate(path, day):
    archive = path.with_name(f"{path.name}.{day}.gz")
    assert rotate_state.copytruncate(path, archive, 0)
    return archive


def _delegate(ts, ok=True, backend="agy"):
    return {"ts": ts, "backend": backend, "model": "m", "ok": ok, "seconds": 1.0, "project": "p"}


def test_rotated_paths_orders_archives_then_live(tmp_path):
    feed = tmp_path / "state" / "delegate.jsonl"
    _rows(feed, [_delegate(1.0)])
    second = _rotate(feed, "20261202")
    _rows(feed, [_delegate(2.0)])
    first = feed.with_name("delegate.jsonl.20261201.gz")
    first.write_bytes(gzip.compress(b""))
    later = feed.with_name("delegate.jsonl.20261202-010101.gz")
    later.write_bytes(gzip.compress(b""))
    feed.with_name("delegate.jsonl.bak").write_text("ignored\n")
    assert digest.rotated_paths(feed) == [first, second, later, feed]


def test_read_rotated_reads_gzip_archives_and_the_live_file(tmp_path):
    feed = tmp_path / "delegate.jsonl"
    _rows(feed, [_delegate(1.0), _delegate(2.0, ok=False)])
    _rotate(feed, "20261201")
    assert feed.stat().st_size == 0
    _rows(feed, [_delegate(3.0)])
    notes = []
    rows = list(digest.read_rotated(feed, digest.parse_delegate, "Delegate", notes))
    assert [ts for ts, _, _ in rows] == [1.0, 2.0, 3.0]
    assert notes == []


def test_read_rotated_missing_only_when_nothing_exists(tmp_path):
    notes = []
    assert list(digest.read_rotated(tmp_path / "none.jsonl", digest.parse_delegate, "Delegate", notes)) == []
    assert notes == ["Delegate feed missing."]


def test_readers_include_rotating_feed_between_archive_and_live(tmp_path):
    feed = tmp_path / "delegate.jsonl"
    _rows(feed, [_delegate(1.0)])
    _rotate(feed, "20261201")
    _rows(feed.with_name("delegate.jsonl.rotating"), [_delegate(2.0)])
    _rows(feed, [_delegate(3.0)])

    notes = []
    rows = list(digest.read_rotated(feed, digest.parse_delegate, "Delegate", notes))
    assert [ts for ts, _, _ in rows] == [1.0, 2.0, 3.0]
    assert notes == []
    assert offload_report.read_jsonl(feed) == [_delegate(ts) for ts in (1.0, 2.0, 3.0)]


def test_read_rotated_names_the_archive_in_parse_warnings_and_sums_invalid(tmp_path):
    feed = tmp_path / "delegate.jsonl"
    feed.write_text("not json\n")
    _rotate(feed, "20261201")
    feed.write_text("also not json\n" + json.dumps(_delegate(5.0)) + "\n")
    notes, stats = [], digest.Counter()
    rows = list(digest.read_rotated(feed, digest.parse_delegate, "Delegate", notes, stats=stats))
    assert len(rows) == 1
    assert stats["invalid"] == 2 and stats["lines"] == 3
    assert "Delegate archive delegate.jsonl.20261201.gz parse warnings (1)." in notes
    assert "Delegate parse warnings (1)." in notes


def test_rate_limits_load_feed_spans_a_rotation(tmp_path):
    feed = tmp_path / "state" / "delegate.jsonl"
    _rows(feed, [_delegate(1.0)])
    _rotate(feed, "20261201")
    _rows(feed, [_delegate(2.0)])
    rows = qf_rate_limits.load_feed(tmp_path, "state/delegate.jsonl",
                                    lambda line: digest.parse_delegate(line, include_status_error=True))
    assert [r[0] for r in rows] == [1.0, 2.0]


def _truncated_archive(feed, day, rows):
    """A .gz cut short, as if rotation were killed mid-write: gzip raises EOFError on it."""
    data = gzip.compress("".join(json.dumps(r) + "\n" for r in rows).encode())
    archive = feed.with_name(f"{feed.name}.{day}.gz")
    archive.write_bytes(data[: len(data) // 2])
    return archive


def test_a_truncated_archive_is_noted_not_fatal(tmp_path):
    feed = tmp_path / "state" / "delegate.jsonl"
    _rows(feed, [_delegate(9.0)])
    archive = _truncated_archive(feed, "20261201", [_delegate(float(i)) for i in range(50)])
    notes = []
    rows = list(digest.read_rotated(feed, digest.parse_delegate, "Delegate", notes))
    assert rows[-1][0] == 9.0
    assert f"Delegate archive {archive.name} unreadable (skipped)." in notes
    assert not digest.feed_unavailable(notes, 0)  # one bad archive doesn't blank the whole feed
    # rate limits and offload_report survive it too, and still count the readable rows
    rows = qf_rate_limits.load_feed(tmp_path, "state/delegate.jsonl",
                                    lambda line: digest.parse_delegate(line, include_status_error=True))
    assert rows and rows[-1][0] == 9.0
    assert offload_report.read_jsonl(feed)[-1]["ts"] == 9.0


def test_offload_report_reads_archives(tmp_path):
    feed = tmp_path / "ask_local.jsonl"
    _rows(feed, [{"ts": 1, "ok": True}])
    _rotate(feed, "20261201")
    _rows(feed, [{"ts": 2, "ok": True}])
    assert [r["ts"] for r in offload_report.read_jsonl(feed)] == [1, 2]
    assert offload_report.read_jsonl(tmp_path / "missing.jsonl") == []
