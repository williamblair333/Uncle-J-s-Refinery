## 2027-01-01

- **Stopping the approval service denies a waiting request at once and logs it.** It used to wait until systemd killed it after 90 seconds, and the request left no line in the log. Needs a run of `qf-approver-setup.sh` to go live.
