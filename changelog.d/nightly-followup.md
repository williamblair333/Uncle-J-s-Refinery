## 2027-01-02

- **The morning health alert can't be held up by a stuck program any more.** When a program the health check had started ignored the stop signal, the alert waited for it past the time limit.
- **A cut-off log rotation is finished by the very next run.** Until now that happened only once the new log was over its size limit again.
