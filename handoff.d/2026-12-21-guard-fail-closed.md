## 2026-12-21 — surface guards fail closed

- If every Bash or Edit call is suddenly blocked with "HOME is unset" or "jq not found", fix that on the host; the guards now stop work rather than let it through unchecked.
- Still open by nature: names assembled at runtime by an interpreter can't all be seen by reading the command text.
