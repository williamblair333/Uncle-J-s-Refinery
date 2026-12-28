## 2026-12-28: the stale-sample fault waits for real work

- qfwatch remembers when a session first wrote past its old sample in `<state_file>.working`. A new
  sample, another session id, or a transcript that stood still for over 5 minutes restarts the clock.
- Limit: a broken status line is never reported when the session works only in bursts under 5 minutes
  with longer idle gaps, when every tool call runs longer than 5 minutes, or when the poll interval
  is over 5 minutes. Adding up the working time instead would close the first one.
