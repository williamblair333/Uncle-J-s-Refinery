## 2026-12-25

- The health check now warns about a host that is listed in `config/hosts.txt` but has never reported. Until now such a host left no trace: only hosts with a saved report were checked. `scripts/host_report.py --collect` records when each listed name last answered, and the last error, in `state/host-collect.json`.
