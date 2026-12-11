- QF 3.3, the first live run (anatomy-lab #7, run 2004). The plumbing worked: bridge 200, fetch, judge
  d25ff9a90c68, relay closed. The job then died because rebuild-all selected 3 legacy figures (bloom-a, bloom-b,
  token-bucket) that have no SOURCE.md and no manifest. This PR skips legacy figures (decided from BASE only) and
  fails clearly on missing or deleted manifests. After merge: re-vendor the workflow into anatomy-lab #7
  (byte-identical check) and re-run. Backlog "Review later": bring the 3 legacy figures under the gate
  (SOURCE.md + manifest; they must pass C1-C16).
- Workflow + tests: agy. Test fix (git rm removes the dir), README, mutants: Claude. Codex reviews.
