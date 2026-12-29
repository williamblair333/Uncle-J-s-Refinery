## 2026-12-29: hand-off check and negations

- `scripts/handoff_watch_check.py`: each "click merge" match is judged by the words right before it (`_NEGATED`), and `_BOT_MERGES` treats "not ever" like "never". Found when the check blocked a message that told William not to click merge.
