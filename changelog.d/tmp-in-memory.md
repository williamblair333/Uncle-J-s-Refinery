## 2026-12-27

- The healthcheck warns when `/tmp` is kept in memory and holds 8 GB or more, and names the largest folders by size. `TMP_MEM_WARN_GB` sets another limit. Until now it warned only at 80% full, which is 19 GB on the main PC: 12 GB of old test folders went unnoticed while swap was full and the local model was slow.
