## 2026-12-26

- A change to `config/docs-index-ignore.txt` reaches the docs index. The watcher brought the index up to date after a merge without reading the list, and the re-index script then skipped the repo as current, so the list that merged on 2026-12-25 did nothing until it was applied by hand.
