## 2026-12-27

- The nightly docs re-index no longer depends on how each line of jdocmunch's embeddings file is spaced or ordered. If it can't read the file at all, it logs a WARN instead of rebuilding that index every night.
- Its log gives the reason again when it skips an index whose manifest is unreadable, has no source folder or has another version. The reason was lost before.
