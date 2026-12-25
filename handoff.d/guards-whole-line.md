## 2026-12-25: guard fixes from the outside review

- Codex reviewed the command guards. Two findings held up and are fixed; the approval-gate one did not reproduce. Replayed on 14 days of real calls: 35 new refusals in 20,439, all wide searches or lines that `cd` into a protected project.
