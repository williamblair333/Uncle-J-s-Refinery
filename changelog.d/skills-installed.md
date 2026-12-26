## 2026-12-25

- The healthcheck fails when a skill in `global-skills/` isn't installed, and names it. It looked for five skills by name, so a skill that came with a pull could stay unknown to every session, as on 2026-05-26. The fix it prints is `bash install-reliability.sh`.
