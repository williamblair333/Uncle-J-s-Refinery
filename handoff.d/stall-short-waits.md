## 2026-12-26: stall-guard, two kinds of false refusal

- Found by reading its 33 refusals from 2026-12-25 14:07 to 12-26, about 28 hours. The log has 148 since 12-12; the others are in the rotated `state/hook-blocks.log.20261225` and weren't read. Old against new on 76,849 real Bash calls of 45 days: 78 distinct commands are no longer refused, none is newly refused. They were read (long ones shortened): each is a fixed wait, or a job whose status is printed first.
- Still refused: a second job after the first one's status was printed (four harmless loops are refused with it); `job > log; tail log | cut` without the status printed, `tail -f`, anything with `$( )` in a short wait, and, from agent's review of #1005, an endless device, a reading command with no file (it waits on stdin) and a wait of 4,000 seconds or 60 minutes and more.
- Accepted: `sleep 1; cat some.fifo` passes, since a pipe file can't be told by its name.
- Not measured: the share of false refusals left, with a rule written first and blind labels (`scripts/guard_fire_bench.py` doesn't know this guard yet).
