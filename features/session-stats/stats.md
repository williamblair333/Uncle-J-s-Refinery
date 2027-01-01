---
description: Show a weekly activity table from Langfuse — traces and observations by day and project
allowed-tools: Bash
---

Show the Uncle J's Refinery session stats report.

Steps:

1. Verify the repo root is `/opt/proj/Uncle-J-s-Refinery` or a descendant.
   If not, say so and stop.

2. Execute:
   ```
   bash /opt/proj/Uncle-J-s-Refinery/features/session-stats/stats.sh
   ```

3. Print the markdown table as-is. Do not reformat it.

4. If a line under the table says `Truncated`, say that older traces are missing from it.

5. If Langfuse credentials are missing or the API is unreachable, say so
   and suggest: `bash /opt/proj/Uncle-J-s-Refinery/install-langfuse.sh`

Do not attempt to fix failures — stats.sh is authoritative.
