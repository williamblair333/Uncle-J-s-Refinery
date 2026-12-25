## 2026-12-25: dreaming and Langfuse failures

- The nightly run uses uj-notify's own clone, so the fix works there only after that clone is updated.
- Open: no alert when the nightly dream fails several nights in a row. The health check could look at the age of the newest pulled note.
