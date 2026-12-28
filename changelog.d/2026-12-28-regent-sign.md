## 2026-12-28

- New `scripts/regent/sign.py`, `scripts/regent/enroll.sh` and `scripts/regent/install-bot.sh`: William approves one pull request with a touch of his
  security key. Guide: `docs/regent.md`. It is off until
  William runs the installer, which wants a touch from every key first.
- The tests of `scripts/regent/install-bot.sh` also pass where CI runs as root. The installer still refuses root.
