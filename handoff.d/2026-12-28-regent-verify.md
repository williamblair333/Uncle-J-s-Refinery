## 2026-12-28: regent mode, step 1 of 3

- `scripts/qf_merge/regent.py` only parses and checks. The merge bot doesn't call it yet, so approvals work as before.
- `ssh-keygen -Y verify` accepts a security key signature made without a touch; a test shows it. So the touch flag is read
  from the signature. Keep that check if this code is ever simplified.
- `after` is when he last asked for changes. It is compared with the signed issue time, because an old comment can be
  posted again by anyone.
- Next: use it in `qf_merge.py` with a two minute wait, then the signing script and the runbook.
