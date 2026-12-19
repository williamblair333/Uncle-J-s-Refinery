- qfmc: `apply` no longer runs the protected-file probe or starts `qf-merge.timer`; it logs "probe not run".
  New `qfmc probe` runs both probes with the installed qf-merger token and on a pass writes `probe.json`
  (token id, installed `qf_merge.py` sha256, time). New `qfmc enable-timer` (no Gitea login) starts the timer
  only when `probe.json` matches the current token and `qf_merge.py`. Apply and every probe delete the old pass.
  `check` reports whether a pass is recorded. Reason: four live probes inside apply failed on 12-18 with a 405
  a 28.4.0 container never reproduces (shrink scope, option a).
