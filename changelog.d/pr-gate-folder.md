## 2027-01-02

- **The PR gate looks at the repo the command goes to.** `cd /other/repo && gh pr create` was checked against the session's own folder, so a PR could be refused or let through because of the wrong project.
