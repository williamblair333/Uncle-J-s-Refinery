## 2026-12-14 — dream-pull walks search-only ancestors (f6 run 1 fix)

- The 09:30 pull refused both source dirs: `[Errno 13] Permission denied: 'uj-notify'`. The walk opened every path
  component O_RDONLY, which needs read; bill has only --x on /var/lib/uj-notify and its state/ by design.
- Ancestors now open O_PATH|O_DIRECTORY|O_NOFOLLOW (search is enough). The listed directory and the files still open
  O_RDONLY. A symlinked ancestor or source dir is still refused (new pins). Red on main, green with the fix.
