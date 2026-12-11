- Fixed agy `edits=True` jobs being denied writes to surface files in their own repo. The
  guard's headless clearance no longer needs the hook's cwd, which agy can omit; the cleared
  root alone scopes it. A surface deny now ends with the headless check that failed.
  `~/.cache/agy-scratch` stays a surface (Codex review: an uncleared job could stage a script
  there and run it to write the checkout).
