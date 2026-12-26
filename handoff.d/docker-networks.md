## 2026-12-25: Docker's address ranges

- The healthcheck now watches them (`check_docker_networks`). The first run on dma64 found 8 of 31 left and seven leftovers of CI jobs from 12-16 to 12-22, so the shortage of 2026-11-29 was coming back.
- The runner leaves a network behind when it restarts in the middle of a job (seen in its log for 12-22). Don't use Docker 26.1's `dangling=true` filter to find unused networks: it lists busy ones too.
- Still open: the lasting fix (`default-address-pools` in Docker's `daemon.json`), which only takes effect when Docker restarts.
