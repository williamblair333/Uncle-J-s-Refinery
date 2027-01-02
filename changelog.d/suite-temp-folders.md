## 2027-01-02

- **CI: the three test processes no longer share a temp folder.** One that ended could delete the files of one still running, and a good PR then failed (#1129: 1 failure and 22 errors).
- **A failed part of the suite keeps its temp folder, and the output names it.** A passed or stopped one leaves nothing in `/tmp`.
