## 2026-12-26

- A branch that changes the installer, a hook or settings can't be handed over without a clean install pass for its commit. Since 2026-12-19 every pull request goes through `scripts/agit_handoff.py`, which never asked for one.
- `scripts/clean-install-gate.sh` records its pass in `state/clean-install-gate.json`, and `scripts/gitea_pr.py` asks for that one. It used to accept the first-run gate's report, which doesn't run the installer.
