## 2026-12-18 — just small honours a host override (tc-vmh-01)

- tc-vmh-01 runs its own llama-small model (MiniCPM5-15B-A2.5B Uncensored, llama.cpp b13119) through a git-excluded `docker/llama-small/compose.override.yaml`. `scripts/small.sh` now includes that file when it exists, so `just small up -d` keeps it. Hosts without the file are unchanged (tested).
- Known dcup limit: with two -f files it checks ports only in the last one ("No exposed ports in …override… skipping registry check"), so a host override hides the base file's port from the check. 8096 is claimed on tc-vmh-01 from the first start. Fix belongs in dcup.
