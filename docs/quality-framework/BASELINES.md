# Stage 1 baselines

Measured 2026-12-03, before any part of the plan was switched on. Read-only: nothing in any repo
or setting changed to take these. Accepted by William 2026-12-03.

## 1. Spore's time per build attempt

**Median 38 minutes across 7 attempts. The last full successful build took 110 minutes.**

- **Source:** spore keeps its newest 10 build logs per profile in
  `~/.local/state/spore/builds/<profile>/` (`scripts/buildlog.py:26`). Duration is each log's
  creation time to its last write. Only `usb-mtw2-2026-11` had logs: 9 runs, 11-30 to 12-01.
- **Attempts:** 6, 7, 18, 38, 49, 59 and 110 min. Three failed: 6 min (boot-test login timeout),
  18 min (mkosi postinst exit 2) and 59 min (Plasma session probe timed out). Two more ended in
  under a minute at preflight ("target serial mismatch") and aren't counted.
- **Caveats:** durations include the wait while William typed the serial confirmation, and the
  drive write. The log reports the write alone at 17 and 51 minutes on two runs.

## 2. Defects reaching main (spore)

**7 of 34 merged PRs from 11-19 to 12-03 were fixes:** #12, #14, #19, #22, #30, #31, #33.

- **Source:** the Gitea API, counting spore's merged PRs whose titles start with fix, revert or hotfix.
- **Not counted in the 7:** an image defect that reached a real machine (tc-vmh-02: system groups
  owned by root, no sshd), filed in spore `requests/inbox/2026-12-02-system-groups-lost-in-image.md`.
- **Caveats:** spore's first merged PR in the window is dated 11-29, so this covers about 5 days.
  The title count misses fixes that weren't labeled as fixes.

## 3. William's time steering agents (proxy)

**14 to 44 hours a week.**

| Week | All projects | Spore |
|---|---|---|
| W42 | 14.0 h | — |
| W43 | 25.2 h | — |
| W44 | 26.3 h | — |
| W45 | 20.4 h | — |
| W46 | 13.8 h | — |
| W47 | 39.1 h | — |
| W48 | 43.5 h | 147 min |
| W49 (Mon–Wed morning) | 16.4 h | 412 min |

- **Method:** every Claude Code transcript, using the same prompt filter as `scripts/meta_questions.py`.
  - Time between William's consecutive prompts in a session counts when the gap is 10 minutes or less, plus 1 minute per prompt.
  - Overlapping sessions are merged into one wall-clock timeline.
- **Caveats:**
  - This is all steering time; reviews and fixes can't be separated from new work.
  - Automated prompts that pass the filter would inflate it.
  - No tool measured this before; it's a proxy.

## 4. William's "why didn't you…" count

**13 in W48 (0.15 per session). 4-week average 0.07, trending up.** W47: 11; W49 so far: 4.

- **Method:** `python3 scripts/meta_questions.py`, run without `--out`.
- **Caveat:** matching is lexical. The script's own measurement puts precision at about 23 of 27,
  so it's an estimate.

## Notes for later stages

- **Stage 2 review budget:** spore merged 34 PRs in about 5 days, roughly 48 a week. The planned
  budget of 40 cloud review calls a week would run out on spore alone. Revisit it before Stage 2.
