## 2026-12-26: every feature installer is run twice before it ships

- **Fixed:** `features/ralph-cron/install.sh` looped forever with `NON_INTERACTIVE=1`, because nobody could answer its first question. It now takes the plan from `RALPH_PRD`, or stops and says so.
- **Fixed:** without its Telegram keys, `lib/notify.sh` crashed any script that runs under `set -u`, after the script had done its work. It now names the missing key, and the script goes on.
- **Changed:** `just idempotence-gate` runs all 18 feature installers twice, up from 14: codex, stack-alerts, ralph-cron and github-webhook are new. It also compares the files they write outside `~/.claude`: Codex's config, user services and `.env`. A test fails when a new installer isn't on its list.
- **Fixed:** `install.sh` stopped halfway on a machine with systemd when `USER` wasn't set, as in cron or a bare container. It and `install-langfuse.sh` now ask `id -un`.
