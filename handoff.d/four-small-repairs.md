## 2027-01-02: four small repairs

- From a second look at #1113, #1114, #1117, #1120, #1121 and #1124 by another model; its three claims were real, one of them known.
- `features/product-quality/hooks/pr-gate-guard.sh`: `cd`, `pushd` and `popd` count only at the start of a command. `command cd` isn't seen.
- `scripts/wheelhouse.sh`: a failed `verify` removes `verified-at`; the copy stays.
- `install.sh`: the PyPI answer goes to a file. A test refuses `again ... |`.
- Known and left: `git clone --depth 1 >log URL` still passes the alternatives gate.
- `tests/test_qf_approver_bot.py` passed all 26 tests and then crashed (exit 134) in 2 of 6 runs: a thread of its stand-in server still printed an error while Python ended. Closing that server now waits for its threads.
- Its stop test failed once in 12 runs: a stop signal in the instant a request connects makes Python's socketserver close the connection without an answer. `client.py` refuses an empty answer and the log has the denial, so only the test waits now.
