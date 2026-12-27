## 2026-12-27

- `just recall-bench` leaves out memory probes whose session is no longer in the memory store, and names them. The nightly export removes sessions that turn out to be private, and the bench counted each as a miss: memory read 67.5% instead of 75%, the same as on 2026-12-06, and paraphrases 53.3% instead of 61.5%. When more than a quarter are gone it fails, so a real loss can't look like a better score.
- `STANDARDS.md`: retrieval-recall-bench is done. The nightly job has installed an upgrade on the main PC and scored all five tracks after it.
