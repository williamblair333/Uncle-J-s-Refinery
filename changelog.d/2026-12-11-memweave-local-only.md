- memweave: the transcript export drops sessions that worked in local-only directories (cwd under a root, or a
  tool call naming one), with roots in `config/memweave-local-only-roots.txt`. It refuses to run if that file
  is missing. patentengine and business are added to the project exclude list too.

- Codex review fixes: missing dotted roots kept, shell operators after a root match, one unreadable transcript no longer aborts a project, RecursionError treated as unparseable.
