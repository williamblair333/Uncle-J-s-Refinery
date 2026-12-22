## 2026-12-22 — paste-ready: clean files for text you paste elsewhere

New skill. When an agent writes an email, reply, ticket, form field or post for you, it now also saves each field as a plain-text file in `~/paste` and gives you the command that copies it. Wrapped lines are joined, curly quotes are straightened and markdown marks are removed; letters like é stay. The files are readable only by you. The script never touches the clipboard and never sends anything.
