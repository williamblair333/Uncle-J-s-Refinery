- QF 3.3 figure workflow: the builder and checker survivor checks ignore zombie threads, because the job
  container's PID 1 (`sleep`) never reaps orphans. Any other state still fails. Up to 5 kill rounds run,
  threads are checked one by one, and a `ps` error fails closed. Found by the anatomy-lab #7 run.
