## 2026-12-30

- **Added:** `just video "PROMPT" --ref START.png` makes a clip that starts from a picture, and `--last END.png` also fixes where it ends. The delegate `make_video` tool takes `ref_image`, `last_image`, `frames`, `seed`, `width` and `height`. Bad sizes and frame counts are refused before ComfyUI starts. It needs four more model files (21.8 GB): `just comfy-models wan2.2`.
