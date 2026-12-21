## 2026-12-21 — Skill router reads documents with long paths

"review <path>" now names the review skills when the path is longer than 80 characters. Before, such a prompt matched nothing. This was also why two `tests/test_skill_router.py` tests failed under `pytest -n 4`: pytest-xdist adds a folder to the temporary path.
