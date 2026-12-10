## 2026-12-10 — QF secret_scan: score words, not sentences (Stage 1 false blocks 1 and 2)

- **Fixed:** the entropy rule scored a whole quoted string, so a sentence or f-string mixing braces, `$`, digits and mixed case passed 4.5 bits/char though no word in it did. It blocked spore #53 (job 7268) and #54 (job 7270). It now scores each word (wrapper punctuation stripped), with the same 24-character minimum. Real-format tokens inside prose (random 32, JWT, PEM line, 40-hex with a token name, ghp_, AKIA) are still found; tests build them at runtime.
- **A/B over the last 300 commits of the Refinery and spore (68,420 added lines):** old 503 entropy findings, new 118; all 385 dropped are prose or code (Heretic first pass, then a mechanical screen: no dropped line has a token-like word). None added.
- waivers.py and the #619 test reworded so every added line also passes the older scanner that still judges spore until this is vendored.
