## 2026-12-14 — q87 part 1

- First live read-only run (drift audit --check from the worktree): the public Refinery mirror shows 136
  non-main heads (merged and open branches alike). The nightly will report it until the cutover.
- Part 2 is William's choice (RUNBOOKS options 1-3): it changes Gitea mirror settings or adds a host credential.
- Lesson (worker): the unit tests faked gitea_json and hid an owner/name bug; only the live --check caught it.
