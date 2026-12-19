## 2026-12-19 — chat page: "ran out while thinking" error and a date line

- When Think first spends the whole `CHAT_MAX_TOKENS` cap reasoning (empty answer, finish_reason `length`, reasoning present), the page now says "ran out of room while thinking (cap N tokens): untick Think first, or raise CHAT_MAX_TOKENS" instead of "empty answer (finish_reason length)". Seen on tc-vmh-01 with the 1024 cap.
- Every Heretic request starts with a system line "Current date and time: <weekday> <date> <time> <zone>" (merged into a leading system message if one exists). It isn't saved in the chat file. Tests: `tests/test_local_chat_think_date.py`.
