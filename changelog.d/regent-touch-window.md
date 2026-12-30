## 2026-12-30

- **Fixed:** approving with the security key (`scripts/regent/sign.py`) keeps asking until `REGENT_TOUCH_SECONDS` is over. The key itself stops waiting after about 30 seconds, and a missed touch was then reported as "incorrect passphrase". It now says "no touch in time", and a key that wants its PIN says that. Two keys that are both plugged in are asked in turn.
