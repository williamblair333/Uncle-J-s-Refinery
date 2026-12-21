## 2026-12-21 — Sessions answer William before their next tool call

- **Added:** `answer-first`, a hook on every tool. When William types while a session is working, its next tool call is refused until it has written him visible text. Messages from other sessions and background notices don't trigger it. One message can hold at most six calls, any error lets the call through, and `ANSWER_FIRST=off` turns it off.
- **Why:** on real transcripts from the two weeks before, 98 of his 169 mid-task messages were followed by a tool call before any reply. In autark session 95221db9, two corrections went unanswered.
- **Check it:** `python3 hooks/discipline/answer_first.py --bench 14` counts his mid-task messages and how many would have been held. If it sees none, Claude Code may have changed how it records them.
- **Limit:** it checks that he got a reply, not that the reply was a good one.
