## 2026-12-25: someone is told when the scout or the Telegram gateway stops

- **Added:** both jobs leave a one-line heartbeat in `/srv/agent-outbox/heartbeat` (`UJ_HEARTBEAT_DIR` changes it). `healthcheck.sh` on the other account fails when the gateway hasn't polled for 30 minutes or the scout hasn't run for 48 hours, and its 07:00 job sends that to Telegram without needing the gateway. Set up once, as the agent account: `mkdir /srv/agent-outbox/heartbeat`. Undo: remove that folder.
- **Fixed:** the cron catch-up check recognises the script's name, so it no longer warns on an account whose crontab line carries no tag.
- **Fixed:** a lock left behind by a power cut stopped the Telegram gateway for good. It is removed after an hour, and one poll can't hang longer than 60 seconds.
