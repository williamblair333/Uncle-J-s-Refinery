# CHANGELOG fragments

Name each file `YYYY-MM-DD-<topic>.md`.
Write the full entry starting with `## YYYY-MM-DD — title`.
Run `just changelog` to compile the fragments into `CHANGELOG.md`.
The compiler adds a `<!-- fragment: <filename> sha256:<hash> -->` line directly above each inserted entry.
The hash is the first 12 hex digits of the SHA-256 of the entry text with LF line endings and surrounding blank newlines removed.
On retry, the compiler skips an entry when its filename and hash match a marker outside a fenced code block.
