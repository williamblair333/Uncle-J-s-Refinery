## 2026-12-14 — q88

- Correction (worker): the write that prompted q88 (tests/test_host_report.py) was allowed by design (test-module
  exemption). The real gap, now red-tested: a python stdin heredoc or a variable target writing scripts/, hooks/
  or any .sh/.py surface was allowed (10 probes red on main, all green now; 4 allow-cases unchanged).
- Probes drafted by Codex; its sandbox guard blocked the hook edit and it asked for a clearance token for its own
  session id: refused, the hook change was done here under this session's pre-mortem.
