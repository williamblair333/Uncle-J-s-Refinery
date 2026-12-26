## 2026-12-26

- `surface-write-guard`: a file name inside sed's own search text, as in `sed -i 's/see x.py/see y/' NOTES.md`, no longer counts as a file being written. The files sed edits are still checked.
