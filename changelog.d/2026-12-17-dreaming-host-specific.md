- Dreaming is optional per host: healthcheck expects the `uncle-j-dreaming` cron only when
  dreaming is set up (state/dreaming.env) and reports "not set up on this host" otherwise, like the
  dreaming skill and /dream checks already did. `install.sh` logs the skip, with
  `bash features/dreaming/install.sh` as the fix, to state/install-skipped.log; it does not install it.
  Review: the dreaming skip line is written to install-skipped.log once (`warn ... --once`), not on
  every run; the cron test also asserts record_fail; README notes a host that loses dreaming.env reads
  as "not set up".
