## 2026-12-16 — Scout watchlist: a failed release lookup retries next run (q114)

- **Fixed:** the watchlist stamped `watch_checked` before calling `gh`, so a rate-limited or failed lookup skipped that repo for 7 days. `latest_release` now returns `""` for a repo with no releases (gh's 404 body) and `None` only when gh failed; `None` leaves the entry unstamped.
