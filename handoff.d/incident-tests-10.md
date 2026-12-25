## 2026-12-25: past incidents, round 10

- The GitHub-origin test proves `just waiting` reports such a repo. Nothing stops a merge on GitHub itself.
- `docker/ollama/compose.gpu.yaml` still asks for the GPU the old way, on purpose: `scripts/ollama-up.sh` uses it only on a host with no CDI spec, and says so. The test leaves it out.
- The blocked-engines test proves the chat page names the engines that refused. Nothing checks the engines on a schedule.
