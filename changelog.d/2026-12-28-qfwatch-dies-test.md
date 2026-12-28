## 2026-12-28

- Tests: `test_a_claude_that_dies_after_its_transcript_is_not_up` no longer fails on a busy machine. Its fake claude lived for a fixed 0.3 seconds, shorter than one poll of the watcher under load, so the watcher never saw it alive. It now lives until the watcher has seen it and waits for it to settle.
