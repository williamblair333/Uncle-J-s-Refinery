## 2026-12-25: the approval gate lets harmless reads through

- How it detects an approval didn't change. Replayed on 66,285 past commands: 780 more pass, 1 more is refused.
- `cd` was tried and dropped: the Bash tool keeps the folder for the next call.
