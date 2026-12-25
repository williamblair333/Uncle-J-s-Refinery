## 2026-12-24: a failed MCP registration no longer loses the old one

- **Fixed:** `install.sh --auto-register` removed a server's registration in all three scopes before adding the new one, so a refused add left it unregistered and stopped the installer. It now adds the new one under a trial name first. If that is refused, the old registration stays, the installer warns with the command to run, and the other servers still get registered.
