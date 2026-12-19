## 2026-12-19 — install.sh offers model-fit (opt-in)

- `install.sh` asks "Pick a local LLM that fits this machine?" in Optional features. Default no; `MODEL_FIT=y` answers yes unattended; `--skip-optional` skips it. Yes runs `scripts/model_fit.py --no-bench` (shortlist only, no download) and reports ok, "no model fits" or "failed (rc N)" with `just model-fit` as the retry. It never stops the install.
- Tests: `tests/test_install_model_fit.py` runs the block under `set -euo pipefail` with a stub model_fit.py for default, yes, rc 1 and rc 2.
