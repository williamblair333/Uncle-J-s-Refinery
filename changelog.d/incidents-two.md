## 2027-01-01

- **Two more old incidents have a control**: the Drive token that saw another client's files (gitea-infra refuses such a token) and the restored image without its system groups (spore checks them in every image). Four of 188 are left.
- **The nightly settings audit writes its findings into its log.** Its alert names the first finding and points to the log, which held only counts when cron ran it, so the others were lost.
- **The check that an approval request also says what merges the PR looks at each PR by itself.** "#1109 merges by itself" used to excuse every other PR in the same reply. On 298 real approval requests of 30 days one is stopped now, rightly.
