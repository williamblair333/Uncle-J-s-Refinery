# Risk register (format)

The register lists the risks we know about and chose to live with for now. The real file is private:
`review/quality-framework/RISK-REGISTER.md` in the main checkout, next to the QF LOG, FINISH and BACKLOG.
`review/` is gitignored. The rows describe attack surface, so they never go in `docs/` or anywhere else
in the tracked tree, which mirrors to a public repo.

## What the nightly audit reports

`scripts/qf_drift_audit.py` reads the register (`QF_DRIFT_RISK_REGISTER` overrides the path). It reports:

- a row whose review date has passed (`risk register: R3 review overdue since 2027-03-14`);
- a row it can't read: a missing field, a date that isn't YYYY-MM-DD, a review date that isn't after the
  accepted date, or a bad or duplicate id;
- a missing or empty register. "risk register missing" is expected on a host without `review/`.

Findings name the row id and dates only, never the risk text.

## The table

The file needs one Markdown table with exactly this header row. Anything outside the table is ignored.

```
| ID | Risk | Why accepted | Accepted by | Accepted | Review by | Source |
| --- | --- | --- | --- | --- | --- | --- |
```

- **ID:** `R` and a number, unique. Never reuse a deleted row's id.
- **Risk:** what can go wrong, in a sentence or two.
- **Why accepted:** why we live with it for now, and what would change that.
- **Accepted by:** `manager` means the QF manager session decided, and William may override it. Only William
  accepts in his own name.
- **Accepted / Review by:** dates as YYYY-MM-DD. The review date must be after the accepted date.
- **Source:** where the risk was found (a LOG entry, a PR, a doc section).

## Adding, reviewing and closing a row

- **Add:** in the same change that accepts the risk, add a row with the next free id.
- **Review:** read the source again. If the risk still stands, set a new review date and add
  `reviewed YYYY-MM-DD` to "Why accepted". Then run `bash scripts/qf-drift-audit.sh --check`.
- **Close:** when the risk is fixed, delete the row and name the fix in the LOG.
