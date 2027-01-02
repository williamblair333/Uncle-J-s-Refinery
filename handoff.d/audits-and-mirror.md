## 2027-01-02: audits, digest, mirror push and offline copies read again

- Eight more unattended scripts looked at; what was repaired is in the changelog.
- Looked at and left: the weekly digest counts only a pull request's last commit, and an unreachable public mirror is information in the drift audit, because the mirror push reports it itself.
- Open: nothing tells when the drift audit, the break-glass audit, the rate-limit check or the weekly digest stops running at all. `healthcheck.sh` doesn't look at their logs.
