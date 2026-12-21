## 2026-12-21 — Surface guards fail closed on input and setup errors

- **Cause:** Claude Code allows a PreToolUse hook that exits 1. Missing jq or HOME could
  leave writes unchecked, and the Bash guard treated malformed input as an empty command.
- **Fix:** both guards block with exit 2 when HOME is unavailable. The Bash guard validates
  one JSON object, checks command type and blocks if it cannot emit a denial.
- **Clearance:** the Bash guard checks write destinations against the token name before
  allowing scratch writes. It also checks computed names and base64 decoded into a shell.
- **Limit:** static inspection cannot identify every path assembled at runtime.
