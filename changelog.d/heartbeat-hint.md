## 2026-12-25

- **Fixed:** the health check's hint for a missing heartbeat folder now sets `umask 022`. Without it, the agent account makes a folder the check can't read.
