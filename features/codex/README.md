# Codex parity installer

## Runbook

### Get inputs

Use Python 3.11 or newer and an existing Refinery stack installation. The MCP
input is the rendered `mcp-clients/claude-code-mcp.json`. An installed checkout
normally has this file. Use `--source /absolute/path/to/claude-code-mcp.json`
to read it from another installed checkout. The tracked `.json.tmpl` contains
unexpanded paths and is the input to the stack's renderer. Older rendered
configs get the delegate launcher from the jcodemunch virtual environment
and the source file's checkout.

### Install

With `CODEX_HOME` unset or empty, install and uninstall use `$HOME/.codex`
(Codex's own default) and print the directory they chose. Set `CODEX_HOME` to
use another directory. For a trial, create a temporary directory inside the
worktree and use its absolute path.

```sh
export CODEX_HOME="$(mktemp -d "$PWD/.codex-parity.XXXXXX")"
just codex-install
```

The recipe runs `features/codex/install.sh`. It calls
`features/codex/install_mcp.py`, `features/codex/install_hooks.py`, and
`features/codex/install_policy.py` to install the MCP entries, hook, and
user policy. The hook installer copies `features/codex/codex_file_guard.py`
into the selected Codex home.

The installer replaces its marked MCP block and preserves unrelated TOML
bytes. It stops if a same-named MCP server is already configured outside the
block. Move those entries aside before retrying if the Refinery should own
them. Changed config files are backed up as `config.toml.bak` and
`hooks.json.bak` when they already exist. A preexisting user policy is saved
as `AGENTS.md.refinery.bak`.

### Configure

Open a fresh Codex session with the selected `CODEX_HOME`. Review and trust
the Refinery command under `/hooks`. Check that the stack backends you need
are running. Delegation uses the stdio `delegate` server with sandbox
networking disabled. Surface clearance uses the current hook payload's
`session_id` in `/tmp/premortem-cleared-<session_id>` and the shared
pre-mortem token format. Reinstall after updating the source policy or guard.

The Bash hook checks paths it can resolve from the working directory. For
guarded paths, unapproved operations must match the read-only allowlist
across the entire pipeline or compound statement. Input redirection is
allowed for read-only commands. Interactive clearance permits Bash surface
edits while the protected-file and token rules still apply. The hook rejects
compound directory changes, inline interpreter commands, and unsupported
shell syntax. A direct Python script operand is treated as a reference to
the script. Keep the filesystem sandbox enabled to enforce access for the
launched process.

### Verify

Run `codex mcp list` and check for `delegate`, `jcodemunch`, and
`jdocmunch`. Use `/mcp` in the fresh session to check server startup and
confirm the delegate tools are available. With the hook trusted, verify
that a Bash read of a dummy `.env` file and an uncleared patch to a dummy
`hooks/x.cfg` are blocked, and that a normal file edit works.

### Undo

Run `just codex-install --uninstall` with the same `CODEX_HOME`. It removes
the marked MCP block, the Refinery hook and guard copies, and restores the
previous user policy if one existed. It leaves the TOML and JSON backups
available for manual recovery. Review any changes made since a backup before
restoring it manually.

## Schema sources

- [Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)
  documents the stdio MCP server fields `command`, `args`, and `env`.
- Room message `codex-029` supplied the `hooks.json` entry format.
  The [Codex Hooks guide](https://learn.chatgpt.com/docs/hooks) documents
  the tool names, `tool_input.command`, `session_id`, trust, and exit-2
  blocking behavior.
