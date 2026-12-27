## 2026-12-27: existing docs indexes get their embeddings

- Belongs with the `fastembed` extra. Merge it before the venv-sync that installs the extra, or the first night only embeds changed files; the next night then catches up.
- The first night takes about an hour for some 250,000 sections. If the model can't be loaded, the job says so, stops rebuilding for that run and tries again the next night.
