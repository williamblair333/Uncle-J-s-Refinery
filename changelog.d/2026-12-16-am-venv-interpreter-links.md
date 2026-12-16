- auto-maintain's agent-clone checks now accept the interpreter links a real `uv venv` creates (`.venv/bin/python*`
  pointing at a root-owned `/usr/bin/python3.N`). Before this, agent's nightly run stopped at startup. All other
  links leaving the clone are still refused.
