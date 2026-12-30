## 2026-12-30

- **Fixed:** `just approve` couldn't read the desk's answers on dma64, because the desk's folder lost its group. The desk now takes the group from the folder above it, and the installer stops when the group is wrong.
- **Fixed:** `scripts/regent/install-desk.sh` puts the service in the home folder that systemd uses, also when the session has another `HOME`.
