## 2026-12-25: the approval gate lets harmless reads through

- How it detects an approval didn't change. Replayed on 66,208 past commands: 2,640 more pass and 19 more are refused (searches such as `grep -v '^$'`).
