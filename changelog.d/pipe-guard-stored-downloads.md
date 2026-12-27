## 2026-12-26

- `pipe_to_shell_guard.py` no longer refuses a single-quoted `bash -c` script that polls an API into a variable, when every command in it is on a short list of harmless ones (`HARMLESS`). Storing first and running second is still refused, and so is piping what the script prints into any program, or saving it.
