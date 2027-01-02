## 2027-01-02: two small hook repairs, both reported by another session

- `alternatives_gate.py` fills in variables that the same command set earlier. A variable counts only when nothing else in the command could have set it; one from an earlier call, `$(...)`, `read`, a loop or a sourced file stays unknown, so that clone is still refused.
- `surface-write-guard.sh` adds the session id to its refusal when the id is plain text.
