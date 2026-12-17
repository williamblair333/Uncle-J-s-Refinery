- Dreaming is optional per host: healthcheck expects the `uncle-j-dreaming` cron only when
  dreaming is set up (state/dreaming.env) and reports "not set up on this host" otherwise, like the
  dreaming skill and /dream checks already did. `install.sh` logs the skip, with
  `bash features/dreaming/install.sh` as the fix, to state/install-skipped.log; it does not install it.
