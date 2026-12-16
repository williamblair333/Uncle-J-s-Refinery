## 2026-12-16 — speech guard: one voice for every project

- `scripts/speech_guard.py` + doctor check `speech-guard` (report-only): flags direct spd-say, espeak, festival,
  paplay, aplay or pw-play calls in the repos of `config/qf-drift-repos.txt`. Projects speak through
  `qf-voice [--id X] -- TEXT` or `scripts/qf-alert.sh`, so the voice is set once in qf-voice's config.
- `config/speech-guard-allow.txt`: qf-voice and `scripts/qf-alert.sh` (its last-resort spd-say fallback).
