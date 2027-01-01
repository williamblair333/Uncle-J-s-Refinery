## 2027-01-01

- **Two more old incidents have a control**: the Drive token that saw another client's files (gitea-infra refuses such a token) and the restored image without its system groups (spore checks them in every image). Four of 188 are left.
- **The nightly settings audit writes its findings into its log.** Its alert names the first finding and points to the log, which held only counts when cron ran it, so the others were lost.
