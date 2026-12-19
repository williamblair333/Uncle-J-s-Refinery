## 2026-12-19 — install.sh model-fit step

- New installs can shortlist a local LLM with `MODEL_FIT=y ./install.sh` (or answer y). It only writes a report to `state/model-fit/`; picking, downloading and wiring the model (as on tc-vmh-01's `docker/llama-small/compose.override.yaml`) is still by hand. Next step if wanted: a recipe that turns the top pick into that override.
- Delegation on 12-19: agy's code tier exhausted until 2026-12-21 10:10 UTC, Codex out, Heretic down on tc-vmh-01; this change was done by Claude.
