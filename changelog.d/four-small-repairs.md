## 2027-01-02

- **The PR gate finds the right folder when "cd" is only a word.** A title with "cd" in it or a path like `/opt/ci-cd` made it check the session's folder instead of the one the command goes to. `cd -` is no longer read as a folder.
- **An offline copy that fails its check loses its older proof**, so the health check warns and the next build doesn't take it for the proven one.
- **The installer's retry can't spoil the answer from PyPI.** A download that broke off halfway was followed by a full one in the same pipe.
- **A test of the approval service no longer fails or crashes now and then.** The service itself was right.
