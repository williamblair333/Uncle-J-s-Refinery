## 2027-01-02: the clean-install gate runs at nice 10

- `clean-install-gate.sh` renices itself first, so it holds on the host, in its container and in CI.
- On a kernel with the PDS scheduler (Liquorix) docker's `--cpu-shares` and `--cpus` have no effect: the container's `cpu.weight` stays 100 and `cpu.max` stays `max`. Use `nice` inside the container.
