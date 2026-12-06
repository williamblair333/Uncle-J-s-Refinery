# CHANGELOG fragments

Name each file `YYYY-MM-DD-<topic>.md`.
Write the full entry starting with `## YYYY-MM-DD — title`.
Run `just changelog` to compile the fragments into `CHANGELOG.md`.
The compiler adds a `<!-- fragment: <filename> -->` line directly above each inserted entry so retries can skip entries already written.
