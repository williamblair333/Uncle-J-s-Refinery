#!/usr/bin/env python3
"""Sync the Refinery stdio MCP servers into Codex config.toml."""

import json
import re
import tomllib
from pathlib import Path

from common import ROOT, codex_home, installer_args, read_optional, update

SOURCE = ROOT / "mcp-clients" / "claude-code-mcp.json"
BEGIN = b"# BEGIN Refinery managed MCP servers"
END = b"# END Refinery managed MCP servers"
BLOCK = re.compile(rb"\n\n" + BEGIN + rb"\n.*?^" + END + rb"\n", re.MULTILINE | re.DOTALL)


def toml_string(value):
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def managed_tables(source):
    servers = json.loads(source.read_bytes())["mcpServers"]
    # Older rendered stack configs registered delegate separately with Claude Code.
    if "delegate" not in servers:
        python = Path(servers["jcodemunch"]["command"]).with_name("python")
        servers["delegate"] = {
            "command": str(python),
            "args": [str(source.resolve().parents[1] / "scripts" / "delegate" / "server.py")],
        }

    # Codex stdio MCP schema: https://learn.chatgpt.com/docs/config-file/config-reference
    tables = []
    for name, server in sorted(servers.items()):
        command = server.get("command")
        args = server.get("args", [])
        env = server.get("env", {})
        if (server.get("type", "stdio") != "stdio" or not isinstance(command, str)
                or not command or not isinstance(args, list)
                or not all(isinstance(arg, str) for arg in args)
                or not isinstance(env, dict)
                or not all(isinstance(value, str) for value in env.values())):
            raise ValueError(f"Invalid stdio MCP configuration for {name!r}")
        table = f"mcp_servers.{toml_string(name)}"
        arguments = ", ".join(map(toml_string, args))
        lines = [f"[{table}]", f"command = {toml_string(command)}",
                 f"args = [{arguments}]"]
        if env:
            lines.append(f"[{table}.env]")
            lines.extend(f"{toml_string(key)} = {toml_string(value)}"
                         for key, value in sorted(env.items()))
        else:
            lines.append("env = {}")
        tables.append("\n".join(lines))
    return b"\n\n" + BEGIN + b"\n" + "\n\n".join(tables).encode() + b"\n" + END + b"\n", servers


def sync(home, source=SOURCE, *, uninstall=False):
    path = home / "config.toml"
    original = read_optional(path)
    raw = original or b""
    before = tomllib.loads(raw.decode())
    existing = BLOCK.search(raw)
    if raw.count(BEGIN) != bool(existing) or raw.count(END) != bool(existing):
        raise ValueError("Malformed Refinery MCP markers in config.toml")
    unrelated = BLOCK.sub(b"", raw, count=1)
    config = tomllib.loads(unrelated.decode())
    if existing:
        owned = tomllib.loads(existing.group().decode())
        expected = {**config, "mcp_servers": {
            **config.get("mcp_servers", {}), **owned.get("mcp_servers", {}),
        }}
        if set(owned) != {"mcp_servers"} or before != expected:
            raise ValueError("Refinery MCP markers enclose unrelated configuration")
    if uninstall:
        if existing:
            update(path, original, unrelated, backup=False)
        return
    tables, servers = managed_tables(source)
    collisions = set(servers) & config.get("mcp_servers", {}).keys()
    if collisions:
        raise ValueError(f"Existing unmanaged MCP servers: {', '.join(sorted(collisions))}")
    updated = (raw[:existing.start()] + tables + raw[existing.end():]
               if existing else raw + tables)
    tomllib.loads(updated.decode())
    update(path, original, updated)


if __name__ == "__main__":
    parser = installer_args(__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    args = parser.parse_args()
    try:
        sync(codex_home(), args.source, uninstall=args.uninstall)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Codex MCP installer: {exc}\n")
