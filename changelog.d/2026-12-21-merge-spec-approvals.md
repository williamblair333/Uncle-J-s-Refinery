## 2026-12-21 — merge bot spec: step 6 matches the code (q167)

- `scripts/qf_merge/SPEC.md` step 6 still said `qfmc.py` sets `required_approvals` on critical repos. That was dropped
  on 2026-12-18: the code leaves the approval fields alone and checks that they didn't change. Text only.
