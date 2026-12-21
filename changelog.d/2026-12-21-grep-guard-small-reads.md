## 2026-12-21 — The code-search guard allows small reads

- **Why:** a block costs the session an extra step. That pays off for a tree search or a big dump, not for
  `grep -n "def test" one_file.py`. Of 275 blocks in 15 days, 109 were followed by a jcodemunch call within three.
- **Fix:** `grep-guard` estimates how much named source a command prints and allows up to 16,000 bytes in total
  (`GREP_GUARD_SMALL_READ`; `0` restores the old rule). Tree searches, wide globs, whole large files and anything
  it can't size stay blocked. The block message says so.
- **Also:** `$PY -m pytest tests/x.py` is no longer taken for a read.
- **Replayed on real commands, 2026-12-06 to 12-21:** 38% of 275 blocks go away. The allowed reads I could safely
  rerun (47) print about 1 KB at the median; one went over the limit, at 17.8 KB.
- **Limit:** there's no total per session, so many small slices can add up.
