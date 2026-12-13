## 2026-12-08 — agy silently allows a read when its guard cannot run

- In the live check, `agy -p` read the file with no warning when the hook command pointed at a missing script. The Antigravity README records this result in step 3.
- Run `bash scripts/refinery-doctor.sh --check agy-file-guard` to check the installed hook and probe a denied read. Add `--fix` to rerun the installer and verify the repair. Restore any manually edited hook entry first so the installer recognizes it.
