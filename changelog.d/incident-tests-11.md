## 2026-12-25

- Three more past incidents have a regression test (`tests/test_past_incidents_11.py`): the first-run gate gets past an ignored folder it can't read and still copies a brief that isn't committed, the pysqlite3 wheel is only asked for on Linux, and the installer leaves the health check for after the restart. The delete-guard failure that only showed on one machine and the refused Langfuse login are linked to the tests they already had. 29 incidents are still open.
