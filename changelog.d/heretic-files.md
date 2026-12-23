- `ask_heretic` takes `files=[absolute paths]` and puts their text in front of the prompt, so a session
  doesn't have to paste it. Credential-like, relative, missing and binary paths are refused.
  A prompt that is too long now says so, instead of calling Heretic unreachable.
