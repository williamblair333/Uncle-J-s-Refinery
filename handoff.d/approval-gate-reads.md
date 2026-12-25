## 2026-12-25: the approval gate lets harmless reads through

- How it detects an approval didn't change. Replayed on 66,243 past commands: 784 more pass, 2 more are refused.
- `cd` was tried and dropped: the Bash tool keeps the folder for the next call.
