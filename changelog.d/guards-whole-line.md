## 2026-12-25: two command guards read the whole line

- **Fixed:** `invention-guard` looked only at the first command on a Bash line. It now checks each one, in the folder a `cd` put it in, and looks through `timeout`, `command`, `nohup`, `time`, `bash -c` and `$(...)`. A search over `/opt/proj`, `~` or `/` after a `;` is refused like one on its own; narrow it or add the exclusion the message names.
- **Fixed:** `pipe-to-shell-guard` understands a file name attached to its flag (`curl -ofoo`, `wget -Ofoo`).
