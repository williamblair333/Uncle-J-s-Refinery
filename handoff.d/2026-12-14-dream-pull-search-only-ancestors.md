## 2026-12-14 — dream-pull O_PATH fix

- Found by the manager from state/dream-pull.log after f6 run 1. ACLs unchanged: bill's --x on state/ is intended.
- After merge: the manager does one manual pull as bill; William's ~/qff6check waits on that.
- Lesson (worker): the run-1 container test checked bill's listing of the outbox but not a full dream-pull run
  through the --x ancestors. Test the consumer end to end under the real ACLs.
