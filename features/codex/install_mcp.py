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
HEADER = re.compile(rb"^[ \t]*\[", re.MULTILINE)


def toml_string(value):
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def table_path(chunk):
    """Key path of a chunk's [table] or [[array]] header."""
    node = tomllib.loads(chunk.split(b"\n", 1)[0].decode())
    path = []
    while isinstance(node, dict) and len(node) == 1:
        key, node = next(iter(node.items()))
        path.append(key)
    if node not in ({}, [{}]):
        raise ValueError("Cannot read a table header in the Refinery MCP block")
    return tuple(path)


def table_chunks(body, starts):
    """Cut body at table headers. A line starting with "[" inside a multi-line string or
    array is not a header: the text before it does not parse, so it joins the next part."""
    if not starts:
        return []
    chunks, start = [], starts[0]
    for cut in starts[1:] + [len(body)]:
        chunk = body[start:cut]
        try:
            tomllib.loads(chunk.decode())
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            if cut == len(body):
                raise ValueError(f"Cannot split the Refinery MCP block into tables: {exc}") from exc
            continue
        chunks.append(chunk)
        start = cut
    return chunks


def split_block(block, managed=None):
    """Sort the block's tables into the ones the installer owns and foreign ones.

    Codex inserts the tables it writes (such as [hooks.state]) before the trailing
    "# END" comment, which lands them inside the block. Returns (names, kept, foreign):
    the server names the block holds; per server, the subtables Codex wrote under it
    (tool approvals such as [mcp_servers."X".tools.Y]), which stay with the server; and
    the foreign tables' bytes, unchanged, to move out of the block. A server is managed
    when `managed` names it, so a server Codex added inside the block moves out too;
    with managed=None (uninstall without a rendered source) every server in the block
    counts as managed. The installer still regenerates [mcp_servers."X"] and
    [mcp_servers."X".env] whole.
    """
    body = block[len(b"\n\n" + BEGIN + b"\n"):-len(END + b"\n")]
    starts = [m.start() for m in HEADER.finditer(body)]
    if body[:starts[0] if starts else len(body)].strip():
        raise ValueError("Refinery MCP markers enclose keys outside any table")
    names, kept, foreign = set(), {}, []
    for chunk in table_chunks(body, starts):
        path = table_path(chunk)
        if (len(path) < 2 or path[0] != "mcp_servers"
                or (managed is not None and path[1] not in managed)):
            foreign.append(chunk)
        elif len(path) == 2 or path[2:] == ("env",):
            names.add(path[1])
        else:
            kept.setdefault(path[1], []).append(chunk)
    return names, kept, b"".join(foreign)


def without_servers(config, names):
    config = {**config, "mcp_servers": {
        name: value for name, value in config.get("mcp_servers", {}).items()
        if name not in names}}
    if not config["mcp_servers"]:
        del config["mcp_servers"]
    return config


def check_preserved(before, updated, names, *, removed=False):
    """Everything but the named managed servers must parse the same after the rewrite;
    after an uninstall none of them may be left behind."""
    after = tomllib.loads(updated.decode())
    if without_servers(after, names) != without_servers(before, names):
        raise ValueError("Rewriting the Refinery MCP block would change unrelated configuration")
    if removed and names & after.get("mcp_servers", {}).keys():
        raise ValueError("Uninstall would leave parts of managed MCP servers behind")


def managed_tables(source, kept=None):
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
        lines.extend("\n" + chunk.decode().rstrip("\n") for chunk in (kept or {}).get(name, []))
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
    try:
        managed = set(managed_tables(source)[1])
    except (OSError, ValueError, KeyError, TypeError):
        if not uninstall:
            raise
        managed = None
    names, kept, foreign = (split_block(existing.group(), managed) if existing
                            else (set(), {}, b""))
    head, tail = (raw[:existing.start()], raw[existing.end():]) if existing else (raw, b"")
    loose = tail[:next((m.start() for m in HEADER.finditer(tail)), len(tail))]
    if any(line.strip() and not line.lstrip().startswith(b"#") for line in loose.splitlines()):
        # They belong to the block's last table, which the rewrite replaces.
        raise ValueError("Keys follow the Refinery MCP block outside any table")
    if uninstall:
        if existing:
            updated = head + b"\n\n" + foreign + tail if foreign else unrelated
            check_preserved(before, updated, names, removed=True)
            update(path, original, updated, backup=False)
        return
    tables, servers = managed_tables(source, kept)
    collisions = set(servers) & config.get("mcp_servers", {}).keys()
    if collisions:
        raise ValueError(f"Existing unmanaged MCP servers: {', '.join(sorted(collisions))}")
    # Foreign tables go after "# END", so Codex's next appends land outside the block too.
    updated = head + tables + (b"\n" + foreign if foreign else b"") + tail
    check_preserved(before, updated, names | set(servers))
    update(path, original, updated)


if __name__ == "__main__":
    parser = installer_args(__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    args = parser.parse_args()
    try:
        sync(codex_home(), args.source, uninstall=args.uninstall)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Codex MCP installer: {exc}\n")
