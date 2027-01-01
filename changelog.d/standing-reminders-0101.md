## 2027-01-01: prompt reminders stay silent on automated notices

- **Added:** `refinery-doctor.sh --check standing-reminders --fix` puts a test in front of each `STANDING INSTRUCTION` prompt hook in `~/.claude/settings.json`. They printed for every automated notice too, 2,792 of 5,285 times in 14 days. Their words don't change, and they still print for people, heartbeats and other sessions.
- **Changed:** `just hook-bench` replays these hooks; its config had them down as setup.
