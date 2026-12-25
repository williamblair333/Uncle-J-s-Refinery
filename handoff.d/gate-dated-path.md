## 2026-12-25: approval guard, false freezes

- Four of the six freezes in the guard's log had this cause. The fifth came from listing the inbox in the same command as reading another file, and still happens: run `ls requests/inbox` by itself. The sixth was a real inbox file with an approval claim in it.
- A wider change (a path counts for its own line only, `ls` isn't a read) was tried and dropped: an outside review found seven ways a real claim could then get past.
