- agy guard fix (2026-12-11): after merge, re-run `features/antigravity/install.sh` from the
  main checkout; the guard agy runs is a copy under `~/.gemini/config/refinery-file-guard/`
  and doesn't follow git pull. Then tell rhcsa-lab, the QF worker and the QF Stage 2 runner
  that agy edits=True jobs can write surface files again.
- Open (Codex review of #644): an uncleared agy job may already be able to stage a script
  with a non-surface name (e.g. `.txt`) in `~/.cache/agy-scratch` and run it through the
  python shim to write the checkout, since sandbox-run mounts both writable. Check before
  any scratch exemption is reconsidered; agy writes to scratch `.py` files stay denied.
