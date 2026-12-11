- `qf-alert.sh`: each log line now ends with `voice=qf-voice|spd-say|none|off`. A fallback to spd-say also warns
  on stderr (`qf-voice not on PATH`), so a silent fall-back to the robotic voice shows up. Found 2026-12-11:
  qf-voice wasn't on PATH (fixed in qf-voice's install-user.sh).
