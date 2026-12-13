## 2026-12-12 — Figure mirror backstop

The workflow template checks both mirror listings and inspects only tree names under `inventions/` at HEAD. Six regression cases cover mirror timing, empty listings, absent inventions and output privacy.

Mirrors copy every pushed ref before CI runs. Keep `hooks/git/invention-prepush.py` active and remove the mirror and its listing in advance. The existing marked-figure tripwire applies independently.
