## 2026-12-26

- `surface-write-guard` drops sed's script before it looks for targets, but only a single-quoted, plain `s/…/…/`. Other delimiters (`s|…|…|`), double quotes and several commands keep the old answer.
