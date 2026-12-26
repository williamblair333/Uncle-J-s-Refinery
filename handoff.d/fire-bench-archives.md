## 2026-12-26: refusal counts that stopped at the last log rotation

- `state/hook-blocks.log` moves to `hook-blocks.log.YYYYMMDD` past 1 MiB. The bench and the replay read only the live file, so on 12-26 "14 days" was 28 hours. The weekly digest runs the replay, so its workaround counts for a week with a rotation were too low as well: expect a step up.
- The 3-day rates in STANDARDS.md were wrong and are corrected. The 2026-12-06 rates there (4.6, 2.1 and 3.6 percent) come from the same tool in a period with rotations on 11-19 and 12-06. They weren't recomputed, so they may be too low; the false-hit shares are of the refusals that were sampled.
- credential-guard: 100 refusals read, 46 real and 54 only words. Decision: leave it. The most common false kind is a search pattern or a log note that names a file; rewording the command is enough.
- delete-guard: 48 refusals read, 34 real, 8 false, 6 unclear. Nothing to change. Next unmeasured: answer-first (50 since 12-12) and preflight-gate (97).
- `test_the_built_wrapper_on_a_real_terminal` failed once in a full run. The wrapper prints its DONE line through a background `tee`, which dies when the terminal closes with the wrapper: in a small stand-in script that logs the same way, lost in 382 of 400 runs started directly and 0 of 400 from a shell that stays open. Only the test changed.
- Time: the replay takes 10 s for 7 days and 24 s for 14; the digest allows 300 s.
