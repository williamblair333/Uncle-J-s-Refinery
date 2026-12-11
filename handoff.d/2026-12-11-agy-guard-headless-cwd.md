- agy guard fix (2026-12-11): after merge, re-run `features/antigravity/install.sh` from the
  main checkout; the guard agy runs is a copy under `~/.gemini/config/refinery-file-guard/`
  and doesn't follow git pull. Then tell rhcsa-lab, the QF worker and the QF Stage 2 runner
  that agy edits=True jobs can write surface files again.
