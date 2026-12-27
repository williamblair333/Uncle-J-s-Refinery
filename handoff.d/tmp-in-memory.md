## 2026-12-27: /tmp in memory

- When the healthcheck says "/tmp holds N GB, and here it's kept in memory", move the folders it names to disk, or delete them if nobody needs them. Check first that no process or container uses them.
