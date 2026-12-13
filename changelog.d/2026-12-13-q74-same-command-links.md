## 2026-12-13 — surface-write guard follows links made by the same command (q74)

- `hooks/pre-mortem-guard/write-targets.bash`: `ln`/`link` operands are parsed (short and long options,
  `-t`, `-T`, `-n`, relative symlink targets, `$HOME`) and each new link is mapped to its target. A later
  write target under a mapped link is classified again as the path it really reaches; the stricter verdict
  wins, so the mapping can only add denies. `ln -s <repo>/scripts /tmp/l; echo y > /tmp/l/a.txt` is now denied.
- `hooks/pre-mortem-guard/surface-write-guard.sh`: also denies when the command links to a surface and the
  scan stopped before its end, or makes a link it can't parse (globs, unknown options) and also writes.
- r2: an `ln` behind `/usr/bin/`, a backslash or a wrapper (`command`, `env`, `sudo`, `timeout`, `nice`, `nohup`,
  `stdbuf`, `exec`, `builtin`) is followed too; `ln` under `xargs`/`find`/`parallel` and `cp -s` count as
  unreadable links; a background `&` finishes the ln's segment before the scan stops.
