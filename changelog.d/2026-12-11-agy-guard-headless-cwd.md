- Fixed agy `edits=True` jobs being denied writes to surface files in their own repo. The
  guard's headless clearance no longer needs the hook's cwd, which agy can omit; the cleared
  root alone scopes it. The jobs' scratch folder (`~/.cache/agy-scratch`) is exempt like
  `/tmp`, and a surface deny now ends with the headless check that failed.
