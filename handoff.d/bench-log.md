## 2026-12-25: the hook bench no longer writes into the real block log

Three guards that log beside themselves weren't redirected in replays. Old replay lines are still in
`state/hook-blocks.log`; they carry `session=bench-`, so leave those out when counting real blocks.
A replay also no longer runs `preflight-gate` (it started real push checks); the bench lists it as not replayed.
