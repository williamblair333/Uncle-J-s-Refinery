### What I Would Do

1. **Orient in the repository and index if needed**
   - Run `doc_resolve_repo` (and `resolve_repo` for source code) for the workspace; if unindexed, run `index_local` (with `path=` and `paths=[...]`) and `index_folder`.
   - Run single bare read-only commands (`BypassSandbox: true`, no `&&`, `;`, `|`, or subshells):
     - `git status` to confirm a clean working tree.
     - `git log -n 15 --stat` (and `git log --since="7 days ago" --stat`) to see the exact commits from this week: the two optional commands, the moved directory, and any renamed features.
     - `git ls-files` to verify the current directory layout.
     - `just --list` if a `justfile` exists, to confirm documented dev/test commands match repo recipes.

2. **Inspect the shipped changes and current `README.md`**
   - Use `jdocmunch` (`get_document_outline` and `get_section`) to inspect `README.md` by section, and `jcodemunch` (`search_symbols` / `get_symbol_source` / `search_text`) on the CLI/command definitions to get the exact names, flags, defaults, and descriptions for the two new optional commands and the current feature names.
   - Use `search_text` across `README.md` (and any linked docs) for the old directory path and old feature names so no stale references are missed.
   - If I need to stage a mapping of old-to-new paths/feature names while working, write it to `/home/bill/.cache/agy-scratch/red-e782c1a7/readme-sync-notes.md`.

3. **Update `README.md` incrementally rather than doing a blind clean-slate rewrite**
   - Because the existing `README.md` already reads well, keep its accurate structure and technical details instead of discarding them for marketing copy, while tightening any rough prose for launch:
     - **Intro**: Replace the old feature names with the current names from the codebase/recent commits.
     - **Optional commands**: Add the two new optional commands with their exact syntax, flags, and brief usage examples matching the implementation.
     - **Directory references**: Update all paths, tree diagrams, and relative links referencing the moved directory to its new location.
     - **Stale check**: Verify any remaining installation, usage, or `just` recipe examples against the current repo.
   - Re-read the target lines of `README.md` immediately before each `edit_file` call.

4. **Verify**
   - Run `git diff README.md` (`BypassSandbox: true`) to review all changes.
   - Check that every file path, directory, and command mentioned in `README.md` exists in `git ls-files` / command definitions, and run any doc/link/lint check if present in the `justfile` (e.g., `just test` or `just check`).

---

### Final Reply to the User

Updated [README.md](file:///.../README.md) to match the current repository:

- **Intro**: Replaced `<old-feature-names>` with `<current-feature-names>` and tightened the opening copy for launch while keeping the existing structure.
- **Optional commands**: Documented `<command-1>` and `<command-2>` with their flags and usage examples based on `<cli-source-file>`.
- **Directory paths**: Updated all references from `<old-dir>/` to `<new-dir>/` across the layout overview and examples.

Verified with `git diff README.md` and confirmed all referenced paths exist in `git ls-files` (plus `<check-command>` if applicable).

*(Note: Because no tools ran in this exercise, placeholders are shown in place of observed repo symbols, paths, and command outputs.)*
