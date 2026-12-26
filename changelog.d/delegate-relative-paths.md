## 2026-12-26

- The delegate tools now also refuse a private file named by a relative path (`review/x.md`, `../business/y.md`, a bare file name). Before, only absolute and `~` paths were checked. The jail hides such files today, so the helper answered without having seen the file.
- The light tier no longer gives its local models a brief that names an existing file by its bare name. They can't open files.
