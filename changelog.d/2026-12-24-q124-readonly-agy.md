## 2026-12-24: read-only agy jobs can check things with a script

- **Fixed:** jobs sent to agy without edits were told to keep throwaway scripts in a folder where the file guard refuses scripts, and a script saved in `/tmp` could not be run. Good answers came back marked "a tool call failed". Scripts saved in `/tmp` now run.
- **Changed:** in a job without edits, shell commands see the repo read-only. Before, a python command could still write there. A job that has to write files needs `edits=True`. In such a job uv doesn't sync and pytest keeps no cache.
