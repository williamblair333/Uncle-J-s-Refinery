## 2026-12-21 — agy-jail starts when an extra is closed to this account

- An extra in `config/agy-jail-extra.txt` that the account isn't allowed to look at is now left out, with a
  message naming it. Before, bwrap refused to start, so no agy job could run in the jail on the agent account.
- Every jail test now proves the jail ran. Six passed without it.
