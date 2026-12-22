## Code exploration in this repo

Use the jCodemunch MCP tools to find and understand code, not Read, Grep, Glob or Bash. Two exceptions:
- `Read` a file right before you edit it: the harness requires it.
- **No jCodemunch tools in this session** (e.g. Codex, which runs with no MCP servers): use your standard file tools (`rg`, `sed -n`, `cat`) and keep going. Don't stop to ask.

**Start:** `resolve_repo { "path": "." }`; if it isn't indexed, `index_folder { "path": "." }`. In an unfamiliar repo, `suggest_queries`. Then `plan_turn { "repo": "...", "query": "your task", "model": "<your model id>" }`: `model` narrows the tool list to your model at no extra request. For a non-code task call `announce_model(model="...")` once instead.

**Obey the confidence `plan_turn` returns:**
- `high`: go straight to the recommended symbols, at most 2 more reads.
- `medium`: explore the recommended files, at most 5 more reads.
- `low`: the feature probably doesn't exist. Report the gap; don't keep searching for it.

**Which tool**

| You want | Tool |
| --- | --- |
| a symbol by name | `search_symbols` (`kind=`, `language=`, `file_pattern=`, `decorator=`; to find symbols *lacking* a decorator, compare with the full set) |
| a string, comment or config value | `search_text` |
| database columns (dbt/SQLMesh) | `search_columns` |
| a file's shape, before opening it | `get_file_outline` |
| symbol source, one id or an array | `get_symbol_source`; with its imports, `get_context_bundle` |
| a line range (last resort) | `get_file_content` |
| directories, languages, layout | `get_repo_outline`, `get_file_tree` (`path_prefix`) |
| who imports a file, or a name | `find_importers`, `find_references` |
| whether a name is used anywhere | `check_references` |
| what a change breaks | `get_blast_radius`, `get_dependency_graph`, `get_class_hierarchy` |
| what changed since the last commit | `get_changed_symbols` |
| unreachable code | `find_dead_code` |

**When a search finds nothing**
- `verdict: "no_implementation_found"`: don't re-search with other words, and don't assume a nearby file (auth middleware) does the missing job (CSRF). Say "No existing implementation found for X. This would need to be created." `related_existing` shows what's nearby, not what exists.
- `verdict: "low_confidence_matches"`: check the matches critically before relying on them.

**After editing:** Claude Code's hooks re-index edited files. Anywhere else, and for 5 or more files at once, call `register_edit` with all the paths.

**Budget:** `budget_warning` in `_meta` means stop exploring and work with what you have. `auto_compacted: true` means results were compressed to fit. `get_session_context` shows what you've already read.
