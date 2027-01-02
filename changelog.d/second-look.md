## 2027-01-02

- **The PR gate sees `GH_TOKEN=x gh pr create` too.** With a setting in front, the command passed without the gate's check. `PRODUCT_GATE_OVERRIDE=1 gh pr create` still works, and is now reported as an override.
- **Containers that an image job stopped for its memory come back within about five minutes when that job dies.** Until now Immich and Langfuse stayed down until the next image job ran.
- **`--region` with only `--width` or only `--height` is refused with its reason.** It used to say that the picture couldn't be uploaded.
