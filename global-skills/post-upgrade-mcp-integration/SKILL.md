---
name: post-upgrade-mcp-integration
description: After any MCP stack upgrade, systematically discover new tools and integrate them into CLAUDE.md routing rules without being asked
type: process
---

## When to use

After any upgrade to jcodemunch, jdatamunch, jdocmunch, serena, or any other MCP server. Trigger immediately on detecting a version bump — don't wait for a user request.

## Steps

### 1. Check for prior work
`.venv-memweave/bin/python scripts/memweave/mw_search.py "upgrade integration <tool-name>" --k 5`
Skip steps already done in a prior session.

### 2. Enumerate current tools
ToolSearch("select:<mcp-namespace>__*", max_results=100)
Run once per upgraded server. Capture the full tool list.

### 3. Check what our docs say
In the stack repo run `.venv/bin/python scripts/tool_claims.py`. It compares sentences in `CLAUDE.md` and
`docs/ROUTING-REFERENCE.md` with the installed code. For each failure, reread the code, correct the document,
then the entry in `bench/tool-claims.toml`. Never delete an entry to get a green run.

Then compare the tool list from step 2 with both documents:
- Tools that aren't mentioned
- Tools mentioned that no longer exist (dropped or renamed)

### 4. Categorize new tools
Group by function (retrieval, navigation, quality, bridging, schema, index management). Use the existing sub-category structure as a template — don't invent new categories unless there's no fit.

### 5. Update the repo's documents, by pull request
- `docs/ROUTING-REFERENCE.md` gets every new tool, with one line on when to prefer it over its neighbours.
- `CLAUDE.md` in the stack repo is loaded in every session, so it gets only what changes a first choice. Remove stale entries.
- Work on a branch in a worktree and open a PR. Don't edit `~/.claude/CLAUDE.md`: it's a copy of the repo's file,
  and the next deploy overwrites it. After the merge, deploy with `bash scripts/refinery-doctor.sh --fix`.

### 6. Clean up redundant memories
If a memweave corpus note covers behavior now captured in a skill or CLAUDE.md rule, remove the note from `~/.uncle-j-memory/memory/`. Memory is for facts that aren't derivable from config; routing rules belong in CLAUDE.md.

### 7. Snapshot
The session is auto-ingested by the Stop-hook; for a durable standalone note, append
"Integrated <tool> vX.Y — added N tools across K categories" to `~/.uncle-j-memory/memory/`.

### 8. Clear post-upgrade flag
```bash
rm -f /opt/proj/Uncle-J-s-Refinery/state/post-upgrade-needed
```
This flag is written by the async upgrade in session-start-autofix.sh. Removing it after
integration completes prevents stale-flag warnings at future session starts.

## Rules
- Do this proactively. Don't wait for the user to ask "did you update the routing?"
- The stack repo's `CLAUDE.md` is the source; `~/.claude/CLAUDE.md` is only ever deployed from it.
- If a promote step fails, diagnose the mechanism rather than retrying blindly.
