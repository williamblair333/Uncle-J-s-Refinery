## 2027-01-01

- **After a pull, the docs index is always refreshed, and a failed refresh is logged as failed.** It ran only when a `.md` file had changed, which left the index behind the current commit. jdocmunch also exits 0 when it fails, so the hook wrote "complete". It uses the nightly job's function now, which reads the answer.
