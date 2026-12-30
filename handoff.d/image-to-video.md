## 2026-12-30: video from a picture

- Asked for by write_well. Wan 2.2 I2V A14B was chosen over LTX-2.5 (needs nearly all RAM) and MiniMax H3 (its licence excludes the USA).
- Measured on dma64: 7.2 minutes and 13.4 GiB lowest free RAM for one 81-frame clip (table in docs/STACK.md). The first frame matches the picture, and with `--last` the last one does too. Not tested: whether a character's face holds.
- ComfyUI's image was gone from dma64 on 12-30 (found by write_well); what removed it is unknown. ai-toolkit's image is gone too and is built again at its next use. `comfy_job.py` now builds a missing image before it takes the GPU.
- `make_image` still ends after 900 s (`JOB_TIMEOUT`); on a slow line a first build can take longer. Then run `just comfy build` once.
