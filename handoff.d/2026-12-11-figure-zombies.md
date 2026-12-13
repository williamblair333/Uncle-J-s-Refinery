- QF 3.3: anatomy-lab #7's run 2011 failed with "builder processes survived". The cause, reproduced in the job
  image: PID 1 is `/bin/sleep`, so the build's orphaned chromium/crashpad processes stay zombies, which pkill
  can't remove and pgrep counts. Now only state Z is ignored, checked per thread (`ps -L`), with up to 5
  kill rounds and fail-closed `ps` errors. Real-container test: a planted zombie plus a live sleeper gives rc 0
  (the sleeper is killed). Residual in the README: a fast forker could slip between kill rounds; per-phase
  cgroups are the full fix (needs runner changes).
- Codex wrote it and reviewed it (thread leaders, race, temp files, test gaps; all fixed). Claude did the
  fail-closed tightening, the repro and the real test. After merge: re-vendor into anatomy-lab #7.
