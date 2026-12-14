## 2026-12-14 — dream.sh: DREAM_PYTHON for clones without a venv (QF f6)

- `features/dreaming/dream.sh`: `DREAM_PYTHON` overrides the venv interpreter (default unchanged). uj-notify's clone
  has no venv; the inline Python is stdlib-only. Test: unset still requires the venv.
