- qfmc after this merges: the manager rebuilds ~/qfmc; William's next run is ONE command, `bash ~/qfmc probe-and-enable`
  (no re-apply: the probe creates bill/qfmc-probe itself). If a probe ever answers "required status checks" again, a
  required scoped workflow now covers owner bill or the instance: see the qfmc README.
- Real 28.4.0 facts behind the probe repo (12-19): POST /user/repos needs write:user (qfmc uses the admin route); a merge whitelist silently drops users without write access.
- Review 12-19 (Claude code-reviewer): grant moved inside the cleanup try; null-whitelist TypeError fixed; both red-checked.
- Test: sqlite seeding waits on the DB lock (full-suite flake).
