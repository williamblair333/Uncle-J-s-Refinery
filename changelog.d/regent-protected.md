## 2026-12-29

- `scripts/regent/sign.py` looks at the files a PR changes (`--checkout FOLDER`) and doesn't ask William for a touch when a protected file is among them: Gitea wouldn't let the merge bot merge it. Leaving the look out takes `--no-checkout`.
