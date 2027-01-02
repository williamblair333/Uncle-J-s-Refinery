## 2027-01-02: install.sh retries its downloads

- The clean-install job failed twice out of 88 runs, both times on the network: `Could not resolve host: github.com`, then no connection to releases.astral.sh. The cause wasn't found; lookups and connections were fine when measured afterwards.
- `again CMD` in `install.sh` gives a download three tries. `INSTALL_RETRY_WAIT` sets the wait (15 s).
