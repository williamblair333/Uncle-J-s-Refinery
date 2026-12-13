## 2026-12-13 — installer idempotence: Codex config and the gate (q76)

- `install.sh`: `jcodemunch-mcp init ... --client none`. Auto-detection appended an unquoted `[mcp_servers.jcodemunch]`
  to the Codex config next to the managed block's quoted one, and Codex failed to start ("duplicate key", 12-13 07:34).
  install.sh registers the servers itself.
- `scripts/idempotence_compare.py`: `settings.json.fail-closed-history.jsonl` is an append-only audit log; the gate passes it
  when the second snapshot only adds lines, and still fails a rewrite. This was the one diff on main and on #601.
