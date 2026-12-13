- Each `qf-alert.sh` log line now ends with `voice=qf-voice|spd-say|none|off`. The field records fallback to
  spd-say, and successful sends keep stderr empty. On 2026-12-11, qf-voice was missing from PATH. This was
  fixed in qf-voice's install-user.sh.
