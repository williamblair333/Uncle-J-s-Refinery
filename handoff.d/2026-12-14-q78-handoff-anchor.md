## 2026-12-14 — q78 handoff copy anchor

- Why: the sealed handoff copy is bill-owned (mode-only seal). Bill can edit a file, re-digest and rename the dir to
  the new sha12; a digest-only check passes that. Only the approval log (qf-approver-owned) anchors a copy.
- Until William re-installs, the running service has no `item` op: the nightly audit reports `approver log mismatch:
  invalid request fields` once per handoff copy. That is expected and clears after `sudo bash ~/qfreinstall`.
- Not done: a qf-approver-owned handoff dir or `chattr +i` (prevention needs root setup and a service FS change).
  Detection is nightly plus the Telegram log copy.
