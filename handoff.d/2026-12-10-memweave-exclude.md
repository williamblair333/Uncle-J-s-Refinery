## 2026-12-10 — memweave: exclude listed projects (Stage 3 data map)

- `config/memweave-exclude-projects.txt` lists Claude Code project directory names to keep out of the shared store and its off-site copy. `MEMWEAVE_EXCLUDE_FILE` can select a different list.
- `--all-projects` skips listed projects and removes prior exports by their project metadata, even after the source transcripts are gone. A direct export of a listed project or an unreadable exclusion list exits 3.
