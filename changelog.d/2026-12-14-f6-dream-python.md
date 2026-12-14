## 2026-12-14 — dream.sh: DREAM_PYTHON for clones without a venv (QF f6)

- `features/dreaming/dream.sh`: `DREAM_PYTHON` overrides the venv interpreter (default unchanged). uj-notify's clone
  has no venv; the inline Python is stdlib-only. Test: unset still requires the venv.
## 2026-12-14 — dream.sh: DREAM_PENDING_DIR (QF f6, #716 r2)

- `DREAM_PENDING_DIR` overrides where held playbooks go (default unchanged: the state dir). On uj-notify they go to an
  outbox bill can read; the state dir with dreaming.env stays closed to bill.
