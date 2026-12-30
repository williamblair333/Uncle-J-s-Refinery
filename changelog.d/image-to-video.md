## 2026-12-30

- **Added:** `just video "PROMPT" --ref START.png` makes a clip that starts from a picture, and `--last END.png` also fixes where it ends. The delegate `make_video` tool takes `ref_image`, `last_image`, `frames`, `seed`, `width` and `height`. Bad sizes and frame counts are refused before ComfyUI starts. It needs four more model files (21.8 GB): `just comfy-models wan2.2`.
- **Fixed:** an image or video job builds ComfyUI's image first when it's missing, with an hour for it. Before, `up -d` started the build and the job's 300-second limit stopped it halfway, so every job failed. Heretic stays up during the build, a second job waits for it, and no build starts during a game.
