- The two manager skills hand commands to the user through `scripts/watched-run.sh` instead of a
  hand-written redirect and `rc=$?` marker. `validate-external-audit` no longer sends the model to
  `judge`, which only the user can start once #906 is in.
