## 2027-01-01: the approval service stops cleanly

- `Channel.close()` wakes the requests that wait for an answer: denied, logged, then the service ends. A closed channel takes no new request.
- The pin of `telegram.py` in `qf-approver-setup.sh` changed, so the installed copy differs until that script has run (sudo).
