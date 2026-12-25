## 2026-12-25: a failed package list no longer empties the offline copies

- **Fixed:** when `uv pip freeze` failed or listed nothing, `wheelhouse.sh build` replaced the good offline copy with an empty one and said OK. That build now fails and keeps the copies. A failed archive of the Python interpreter fails the build too.
