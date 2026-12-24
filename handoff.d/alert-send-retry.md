## 2026-12-23: Telegram alerts retry a failed connection

Two alerts on 2026-12-18 failed with a TLS error while Telegram was reachable right after. The retry covers
that; the cause of the TLS errors is still unknown. If `state/qf-alert.log` shows `curl-35` again, all three
tries failed, so look at the network then.
