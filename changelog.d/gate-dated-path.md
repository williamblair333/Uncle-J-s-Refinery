## 2026-12-25

- **Fixed:** the approval guard froze every command after a session read an old handoff in which one line began with a dated inbox path, such as `requests/inbox/2026-12-02-x.md`. It took the date for a line number in search output, and everything below for inbox text.
- **Fixed:** an approval claim in an undated inbox file is now also seen when the search tool prints the file's path on a line of its own (`rg --heading`, `find -print`).
