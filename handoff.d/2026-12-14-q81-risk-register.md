## 2026-12-14 — q81

- The 14 seed rows live only in the private review/quality-framework/RISK-REGISTER.md. All say "manager" (William
  may override). On 2027-03-14 the nightly audit reports all 14 overdue at once: that's the first review.
- r1 put the rows in docs/ (public mirror); the manager caught it. Lesson (worker): before adding any tracked
  file, ask whether its content may be public. Risk lists, host hashes and hostnames may not.
- Adding a residual from now on: add a row to the private register when it's accepted.
- CI fix (manager, run 2242): an exact-output audit test saw "risk register missing" on the clean CI runner. Tests now
  get a tmp register by default; one test keeps the unset path. Lesson (worker): run the suite with review/ hidden.
