## 2026-12-14 — handoff copies are anchored to the approval log (q78)

- `scripts/qf_approver/log.py` `approved_items(path, sha12)`: after the whole chain verifies, the approved `send` rows
  whose `item_sha256` starts with `sha12` (item_sha256, dest, figure only).
- `service.py`: read-only `{"op":"item","sha12":"<12 hex>"}`; reply `{"ok":true,"items":[...]}` or `not found`.
  Re-pinned service.py and log.py. `client.item(sha12)`.
- `scripts/qf_drift_audit.py` `check_handoff`: every `~/qf-handoff/<dest>/<figure>/<sha12>/` must be sealed (dirs 0555,
  files 0444, no links or special files) and match an approved send for that dest and figure on the full 64-hex digest.
  Findings: `handoff copy changed|not read-only|has a link or special file`, `handoff dir not approved`, `approver
  unreachable`, and once `approver service predates q78 (no item op); run qfreinstall` while the installed service is
  older. Findings name dest and sha12, never the figure.
