## 2026-12-14 — q92

- On the old matcher, 8 new allow cases were red: 7 push or delete forms of a `*-main` branch, plus a bare push
  from one. The 12 new block cases pass on both the old and the new code (they guard against a false negative).
  The full suite of 129 passes.
- The regex fallback (no python3) still has the old false positive, by design: it fails closed.
