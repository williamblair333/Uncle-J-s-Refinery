- `just install-gate` (`scripts/clean-install-gate.sh`) works on every run, not just the first: inside the
  container it takes the shared uv cache back to root before installing. The previous run hands it to the host
  user, and git in uv's git cache then refused it ("dubious ownership"), failing all 17 checks in 2-3 s.
