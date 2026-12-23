## 2026-12-23 — 48 unused skills hidden from the automatic list

William said yes to hiding the skills no session has used in the last two months; he will review them later. Each has `disable-model-invocation: true` in its `SKILL.md`, so it takes no room at session start. Typing `/name` still runs it. To bring one back, delete that line. `docs/SKILLS.md` shows which are hidden.

Still to do: measure a fresh session's first call against 70,161 tokens, and go through the hidden list with William.
