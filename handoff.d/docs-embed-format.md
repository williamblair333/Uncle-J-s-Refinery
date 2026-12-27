## 2026-12-27: docs re-index and a changed embeddings format

- Found by agent's review of #1017. A line "can't read its embeddings file" in state/jdocmunch-reindex.log means jdocmunch changed the format: adapt `HASH` in `scripts/jdocmunch-reindex.sh`.
