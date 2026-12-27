## 2026-12-27

### Changed
- `workaround-scan` now asks only about the session's own move. Of the 82 replies it stopped in 30
  days, about 53 only described a guard or a design ("X instead of Y", "I haven't bypassed it"), and
  each stop cost a turn. On those 82 it now stops 26 and keeps 20 of the 23 real workarounds; on
  3,569 older replies it stops 24 where it stopped 97. Counts before and after this date can't be compared.
- `skill_router` no longer reads pasted blocks or a manager's start-up brief for a worker as
  William's ask. Of 50 prompts it routed in 30 days, 25 were wrong; 21 of those are gone, and every
  right one still routes.
