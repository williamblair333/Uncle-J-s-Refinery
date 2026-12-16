## 2026-12-16 — speech guard

- New doctor check `speech-guard` (scripts/speech_guard.py). A hit means a project calls spd-say/espeak/etc. directly:
  route it through `qf-voice [--id X] -- TEXT` or scripts/qf-alert.sh, or allowlist it in
  config/speech-guard-allow.txt with the reason. First run: clean in 28 repos; 6 listed repos aren't on this host.
- Hand check: `python3 scripts/speech_guard.py` (exit 0 clean, 1 hits, 2 config error).
