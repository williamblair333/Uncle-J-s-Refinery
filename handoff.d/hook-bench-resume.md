## 2027-01-01

- Standard behaviour-bench-per-hook: resume against startup and the unreplayed session-start hooks are measured now.
  14 days: 139 health messages, 137 finish-plan messages and 34 jcodemunch snapshots, each different text read.
  17 health messages hid which check had failed (fixed). 26 of the 34 snapshots were another session's, 2 partly;
  that hook is taken out. `skill-link.sh` and `review-check.sh` never printed anything.
- Other hosts: `bash scripts/refinery-doctor.sh --check jcodemunch-sessionstart --fix` after their next pull.
- STANDARDS.md: the evidence of behaviour-bench-per-hook is brought up to date; it stays partial.
