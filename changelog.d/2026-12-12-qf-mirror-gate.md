## 2026-12-12 — Figure CI detects inventions in mirrored repositories

The figure gate fails when HEAD contains entries under `inventions/` and BASE or HEAD lists a push mirror in `.quality/mirrors.txt`. The diagnostic omits filenames and mirror names.
