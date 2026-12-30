## 2026-12-30: why the key "refused" that morning

- Two requests took 59 seconds together and both ended with "incorrect passphrase". OpenSSH 10.0p2 uses those words for "operation denied" too (`fidoerr_to_skerr` in `sk-usbhid.c`), so the likely cause is a missed touch: a PIN refusal comes at once.
- Not proven on the real key: the fix was tried with a stand-in. Look at the next real approval.
- With two keys plugged in, each blinks for about 30 seconds in turn.
- Call William before each request, not once for two: the second one starts without a word.
