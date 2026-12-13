## 2026-12-13 — q74: same-command links in the surface-write guard

- r2 (manager review): ln behind /usr/bin/, a backslash or a wrapper (command, env, sudo, timeout, nice,
  nohup, stdbuf, exec, builtin) is recognized; ln under xargs/find/parallel and cp -s/--symbolic-link set
  link_unknown; a background `&` finishes the ln's segment, then the scan stops.
- A/B over 277 real transcript commands that use ln/link: 3 newly denied, all a link to a surface dir
  followed by syntax the scan can't read. Workaround for a legitimate one: run the `ln` as its own Bash call
  (the next call's realpath follows the existing link).
- Residual, not followed: links made by interpreters (python os.symlink) or `cp -s`; an `ln` the scan never
  reaches because it stopped earlier (a `$(...)` operand; flagging all of those denied 184 of 268); `ln`
  creating a link INSIDE a surface dir is not itself classified as a write.
