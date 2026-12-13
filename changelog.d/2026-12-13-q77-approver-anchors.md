## 2026-12-13 — approval log anchors: edits to the newest rows are caught (q77)

- `scripts/qf_approver/log.py` `verify(expect_head, min_seq)`: row N's hash must start with the anchor's head, the log must
  have at least N rows, and a broken link names "seq K or K+1". `append` returns `head12`; `cli.py verify --expect-head --min-seq`.
- `service.py`: read-only `{"op":"verify"}` (reply: ok/error, seq, head12 only; malformed = error, not logged). Telegram
  prompts end with `log seq N head H` (the phone keeps an off-machine copy). Re-pinned telegram/service/log/cli.
- `client.py`: qf-send/qf-spend append `seq head12 ts` to `~/.local/state/quality-framework/approver-anchors.log` (0600) after
  every reply; a refusal prints its reason ("denied: not approved").
- `scripts/qf_drift_audit.py`: checks the last anchor through the service nightly; a mismatch or an unreachable service is a finding.
- r2 (manager review): `--undo` archives `approver-anchors.log` next to the archived action log (sha256-checked), and anchors carry `genesis12`; anchors from an older chain give one "approver chain restarted" finding instead of a false mismatch. `setup.sh --check-pins` for William's reinstall script.
