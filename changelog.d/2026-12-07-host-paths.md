## 2026-12-07 — Portable tracked hook commands

Claude hooks resolve scripts through the quoted Claude project directory, and Gemini documents commands relative to the repository root. The auto-skill, skill-manager, and Telegram notification installers update legacy hook commands in place and are back in the idempotence gate. The checkpoint hook stays limited to the main checkout.

The Gemini installer writes the same repo-relative commands and no longer adds a blank line to `GEMINI.md` on each run, so it is back in the idempotence gate too.
