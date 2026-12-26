## 2026-12-26

- `stall-guard` no longer objects to a background command that is only a fixed wait and something short (`sleep 45; echo ready`), or to one that prints its job's status before it reads the log through a pipe.
