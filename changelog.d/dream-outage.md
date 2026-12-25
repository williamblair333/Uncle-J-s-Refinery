## 2026-12-25: a Langfuse outage no longer counts as "no new traces"

- **Fixed:** `dream.sh` took a refused login or a broken answer from Langfuse for zero traces and moved its last-run time on, so those sessions were skipped for good. It now exits 2, logs the reason and keeps the last-run time, so the next run starts from the same point.
