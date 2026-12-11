- QF 3.3 follow-up (manager): pkill/pgrep/ps -u select by EFFECTIVE uid, so a builder process that exec'd a
  lingering setuid-root binary escaped both the kill and the survivor check (true before #658 too). Both loops
  now kill with -u and -U and list with ps -L -u U -U U (procps ORs selectors). Codex wrote it; Claude checked
  the diff, 162 tests and the earlier mutants (7/8, 1 equivalent). After merge: re-vendor into anatomy-lab.
