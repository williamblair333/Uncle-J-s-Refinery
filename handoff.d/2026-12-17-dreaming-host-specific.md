- tc-vmh-01 `just health` failed with cron-missing(uncle-j-dreaming) after `install.sh --yes`.
  Branch healthcheck run there (temp copy, removed): HEALTHCHECK: ok, cron line "not set up on this
  host". After merge: pull on tc-vmh-01, rerun `./install.sh --yes </dev/null` and check the dreaming
  line in state/install-skipped.log, then close requests/inbox/2026-12-16-install-and-healthcheck-unattended.md.
  Review fixes: skip line logged once (warn --once); record_fail asserted; README note on lost dreaming.env.
