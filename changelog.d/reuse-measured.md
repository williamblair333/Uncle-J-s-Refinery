## 2026-12-26: sessions are told to search the tool catalog first

- **Changed:** `CLAUDE.md` tells every session to run `just -g tools <word>` before it writes a new script. The rule stood only in `docs/TOOLS-STANDARD.md`, and 1 of the last 92 new scripts came after such a search.
- **Fixed:** `standards_check.py` crashed when an item's evidence was one long sentence. It now names the item.
