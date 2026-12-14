## 2026-12-14 — drift audit flags workflows that name act-toolcache (QF f11b)

- `scripts/qf_drift_audit.py` gets `check_toolcache`. For each drift-audited repo it reads the default branch's
  `.gitea/workflows/` and `.github/workflows/`, paging a large tree. Any file that names `act-toolcache` is a
  finding: a job can mount the runner's shared cache itself (job-level volumes are always allowed for it), which
  bypasses the per-job tmpfs from QF f11. An unreadable repo or tree is a finding, never a silent pass.
- `gitea_json` with an empty path now requests the repo itself, with no trailing slash.
- Live run, 2026-12-14: 35 repos, 0 findings.
