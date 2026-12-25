## 2026-12-24: a failed MCP registration no longer loses the old one

- `install.sh` tries each registration as `<name>-install-trial` first. If such a name ever shows up in `claude mcp list`, an install was interrupted; the next run removes it.
