## 2026-12-16 — partikus preflight gate trusted

- `config/preflight-trusted.txt` lists `/opt/proj/partikus`. Its one gate, `existing-infra-first`
  (partikus PR #54), stops a `pip`/`uv pip`/`conda` install of torch, diffusers or similar and
  points at the machine's existing GPU services (ComfyUI, llama-server) first. A trailing
  `# infra-checked: <why>` comment lets the install through. partikus is William's own repo
  (Gitea bill/partikus).
