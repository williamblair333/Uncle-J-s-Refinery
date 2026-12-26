## 2026-12-26: the healthcheck warns about a big log nobody rotates

- **Added:** `rotate_state.py --uncovered` lists every file over 1 MB and every folder over 50 MB in `state/` and `~/.claude/state` that no rotation rule or written exemption covers. The healthcheck runs it and warns. The tests only see log names the code spells out; this looks at the disk, so a name built at run time is caught too.
- **Added:** `# exempt <folder>/: <reason>` in `config/state-rotation.txt` exempts a whole folder.
