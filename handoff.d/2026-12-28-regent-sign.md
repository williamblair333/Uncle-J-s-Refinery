## 2026-12-28: regent mode, step 3 of 3

- `sign.py` needs no login. It writes the signed text to a file, and whoever can comment on the PR posts it.
- It checks each signature with the merge bot's own `regent.py`, so there is one copy of the statement layout.
- `qfmc.py` installs `regent.py`. `install-bot.sh` adds the key list and the Telegram settings, only after every key
  answered with a touch. Without the key list the bot ignores signatures.
- `sign.py` kills the whole process group of `ssh-keygen`: its helper would otherwise go on waiting for a touch.
- Open: a trial with the real keys. Not tested with a real key yet: how fast an entry made on another key fails.
- CI runs as root and `install-bot.sh` refuses root, so its tests put a stand-in `id` on the PATH. Check with `unshare -r`.
