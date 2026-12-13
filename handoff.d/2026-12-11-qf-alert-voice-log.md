- The final `voice=...` field in `state/qf-alert.log` records qf-alert's voice backend, including spd-say
  fallback. Successful sends keep stderr empty so callers that merge the streams receive exactly `SENT\n`.
  The paired qf-voice PR puts the CLI on PATH (install-user.sh apply/check).
  Codex wrote it; agy reviewed.
