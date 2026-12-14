## 2026-12-14 — drift audit: public mirrors may show only main (QF q87, part 1)

- `config/qf-public-mirrors.txt` (owner/name) lists repos whose GitHub push mirrors must show only main. The
  nightly drift audit reads each repo's push mirrors and runs an anonymous `git ls-remote --heads` on every
  github.com one; any other head is a finding. Unreadable mirrors are info, not drift.
- RUNBOOKS "Drift audit": the by-hand check and the three cutover options (Gitea can't filter push-mirror branches).
