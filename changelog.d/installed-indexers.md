## 2026-12-25

- Two tests run the installed code and doc indexers on a throwaway repo: a compact dependency graph must keep its edges (2026-12-03), and ignored or dot folders must stay out of the doc index (2026-07-30). The indexers upgrade themselves at night, so either bug could return without a change here. CI doesn't have the indexers and skips both tests.
- The links in `bench/incident-controls.md` work again. They pointed outside the repo and to line numbers that every new HANDOFF entry shifts. They now name the heading, and a test follows each one.
