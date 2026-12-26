## 2026-12-25

- The healthcheck says when Langfuse stops receiving traces: it warns when the newest trace is more than a day older than the newest Claude session, or when Langfuse refuses the keys. The step it replaces accepted a trace of any age and ran only with `--full`, which nothing scheduled uses. It also no longer puts the keys on curl's command line. The step only warns.
