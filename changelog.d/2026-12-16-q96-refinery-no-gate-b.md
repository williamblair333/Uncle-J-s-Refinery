- The weekly digest no longer shows a "Gate runs" row for Refinery. Refinery has no QF gate B until Stage 4, so the
  row always read 0 runs. `config/qf-gate-contexts.txt` drops the line, and a test pins the live file (q96).
