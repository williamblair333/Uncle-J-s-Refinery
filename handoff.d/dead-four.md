## 2026-12-25: three dead scripts removed

- `scripts/force-rules.sh`, `scripts/fts5-guard.sh` and `scripts/memweave/poc_offline_search.py` are gone; git history has them.
- On another host with the Refinery: if `~/.claude/settings.json` still calls `force-rules.sh` (a Stop hook), remove that entry. Until then each turn ends with a hook error that blocks nothing.
