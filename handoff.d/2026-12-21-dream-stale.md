## 2026-12-21 — dreaming last-run after the uj-notify move

- The 09:30 pull now sets both UTC text and file mtime. Healthcheck reads mtime, so repeat pulls still let a stopped job go stale.
