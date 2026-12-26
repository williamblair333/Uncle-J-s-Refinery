## 2026-12-25: telemetry that stopped

- New healthcheck step `Langfuse — traces still arrive` (`scripts/check_trace_freshness.py`), in every run. Machines that share one Langfuse share its newest trace, so one of them stopping isn't seen.
- `--full` no longer fails on missing Langfuse keys: not set up is a skip, like the other Langfuse steps, and partly set up is a warning.
- Three more incidents have a control: this one, the tracking ref of a deleted remote (new test for `check-local-main-unpushed.sh`, no code change), and the caption loop grep-guard refused (fixed on 2026-12-06, only the link was missing). The list is down to 21 without one.
