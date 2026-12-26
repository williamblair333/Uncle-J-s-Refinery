## 2026-12-25

- `just lock-drift` and its healthcheck step read an outdated git package as outdated. They called jcodemunch, the main code server, an unexpected package and printed the command to uninstall it, because uv names a package it will fetch from git by its URL.
