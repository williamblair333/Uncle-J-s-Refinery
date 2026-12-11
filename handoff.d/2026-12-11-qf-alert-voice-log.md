- qf-alert logs which voice backend spoke (last field `voice=...` in state/qf-alert.log) and warns on stderr
  when it falls back to spd-say. Pair: the qf-voice PR that puts the CLI on PATH (install-user.sh apply/check).
  Codex wrote it; agy reviewed.
