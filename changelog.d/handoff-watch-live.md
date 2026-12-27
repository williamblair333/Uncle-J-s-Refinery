## 2026-12-27: the watch check sees a watch that is still running

- **Fixed:** `handoff-watch-check` stopped a reply that hands over a script, although its log was being watched, when the watch was started before the last message. A heartbeat counts as a message, so this was the usual case. A Monitor now counts until it ends or its own deadline passes.
- **Fixed:** the same check stopped a request for a web approval that already said "the merge bot does the rest" or "it merges by itself". Only the words "critical-tier" were accepted.
