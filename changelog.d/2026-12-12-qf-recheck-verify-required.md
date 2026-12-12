## 2026-12-12 — re-check: William's signing keys must require the PIN

- `allowed_signers_ok` (stage3/recheck/recheck.py) now refuses any `william` line without the `verify-required`
  option, so CI accepts a signature only when the security key checked the PIN as well as the touch (QF 3.4b, f18).
- Tests: a spare key (two lines), keys made with `-O application=ssh:qf-recheck`, a line copied from a `.pub` file
  with its comment, and revoking a key by removing its line (real `ssh-keygen` with fixture keys).
