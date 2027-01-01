## 2027-01-01

- `install-desk.sh`: an update of the approval desk that didn't start could be reported as open, because the old desk's sign
  of life counted for the new one. `install-bot.sh` says when approvals by key are paused instead of "on".
- A Gitea token pasted on the line below the word "token" is refused too (`fix-guardrails-token.sh`).
