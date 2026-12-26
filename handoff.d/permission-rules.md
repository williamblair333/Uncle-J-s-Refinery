## 2026-12-25: permission rules that protect nothing

- New healthcheck step `Permission rules` (`scripts/check_permission_rules.py`). It reads your settings and this repo's, not other projects' own settings files. On dma64 today every rule has a usable form.
- It checks the form only, not what a rule covers, and not whether the tool name exists. Two rules run together in one string pass as one.
- The incident list is down to 24 without a control.
